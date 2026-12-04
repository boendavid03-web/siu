# -*- coding: utf-8 -*-
"""SIU 2.0 主动理解引擎（认知层）。

严格按 ``docs/SIU_API_CONTRACT_2.md`` 第 3 节实现：

- 仅标准库；SQLite 表：``proactive_questions / proactive_settings / proactive_mutes``。
- 所有读写强制按 ``user_id`` 隔离。
- 不调用 LLM：候选问题来自模板 + 规则；评分逐项可解释（``score_parts`` 全量返回）。
  预留 ``llm_hook=None`` 参数，默认不使用。
- ``memory_store`` 按契约 §1.2 的方法名做 duck-typing 调用（list / search / add），
  缺失或方法不存在时优雅降级：只靠 ``user_model`` 生成候选。

公开方法签名（契约固定，勿改）::

    pe = ProactiveEngine(db_path, user_id, user_model, memory_store, *, llm_hook=None)
    pe.settings() / pe.update_settings({...})
    pe.generate_candidates(now=None) -> list[dict]
    pe.select_next(now=None) -> dict | None
    pe.answer(qid, answer_text, *, auto_save=None) -> dict
    pe.skip(qid) / pe.mute_topic(topic, days=30) / pe.queue() -> dict
"""

import json
import os
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta
from difflib import SequenceMatcher

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

DEFAULT_SETTINGS = {
    "enabled": True,
    "max_per_day": 3,
    "quiet_start": "23:00",
    "quiet_end": "07:00",
    "allow_topics": [],
    "block_topics": [],
    "auto_save": True,
    "require_confirm": False,
    "paused": False,
}

_SETTING_KEYS = set(DEFAULT_SETTINGS.keys())

#: 画像维度 -> 记忆类型（answer 落记忆时使用）
DIM_TO_MEMORY_TYPE = {
    "basic": "preference",
    "role": "semantic",
    "interest_long": "semantic",
    "interest_short": "semantic",
    "project": "task",
    "goal_long": "goal",
    "goal_short": "goal",
    "skill": "preference",
    "habit": "preference",
    "interaction_pref": "preference",
    "idea": "semantic",
    "experience": "episodic",
}

#: 评分权重（契约 §3，透明固定）
WEIGHTS = {
    "relevance": 0.30,
    "gain": 0.25,
    "time": 0.15,
    "help": 0.10,
    "cost": 0.15,
    "privacy": 0.10,
    "answered": 0.20,
}

#: 各候选来源的规则打分基线（各项 0..1）
_SOURCE_PARTS = {
    "gap":            {"relevance": 0.70, "gain": 0.90, "time": 0.40, "help": 0.60,
                       "cost": 0.20, "privacy": 0.10},
    "stale":          {"relevance": 0.60, "gain": 0.50, "time": 0.30, "help": 0.55,
                       "cost": 0.20, "privacy": 0.10},
    "long_goal":      {"relevance": 0.70, "gain": 0.60, "time": 0.50, "help": 0.70,
                       "cost": 0.20, "privacy": 0.10},
    "repeated_topic": {"relevance": 0.70, "gain": 0.40, "time": 0.70, "help": 0.50,
                       "cost": 0.25, "privacy": 0.15},
    "unfinished_task": {"relevance": 0.60, "gain": 0.50, "time": 0.60, "help": 0.80,
                        "cost": 0.20, "privacy": 0.10},
}

PRIORITY_BY_PRIORITY = {"P0": 0.9, "P1": 0.6, "P2": 0.3}


def _uid(prefix):
    return prefix + "_" + uuid.uuid4().hex


def _now_iso(now=None):
    dt = now if isinstance(now, datetime) else datetime.now()
    return dt.replace(microsecond=0).isoformat()


def _today(now=None):
    dt = now if isinstance(now, datetime) else datetime.now()
    return dt.date().isoformat()


def _parse_hhmm(s):
    try:
        h, m = str(s).split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


def _json_list(raw):
    if isinstance(raw, list):
        return raw
    try:
        v = json.loads(raw or "[]")
        return v if isinstance(v, list) else []
    except (ValueError, TypeError):
        return []


def _parse_dt(s):
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s))
        return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt
    except ValueError:
        return None


class ProactiveEngine:
    """主动提问引擎；按 ``user_id`` 强制隔离。"""

    def __init__(self, db_path, user_id, user_model, memory_store, *, llm_hook=None,
                 validator=None, feedback=None):
        if not user_id or not str(user_id).strip():
            raise ValueError("user_id 必填，不能为空")
        self.db_path = str(db_path)
        self.user_id = str(user_id)
        self.user_model = user_model
        self.memory_store = memory_store
        self.llm_hook = llm_hook  # 预留；默认不调用
        # 投递前复核：来源被禁用/删除/敏感策略变化时，已生成问题也必须阻断。
        self.validator = validator
        # 反馈提供方（siu_understanding.feedback.FeedbackStore），可选。
        self.feedback = feedback
        self._lock = threading.RLock()
        self._conn = None
        self._ensure_dir()
        self._init_schema()

    # ------------------------------------------------------------------
    # 连接与建表
    # ------------------------------------------------------------------

    def _ensure_dir(self):
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent and not os.path.exists(parent):
            os.makedirs(parent, exist_ok=True)

    def _connect(self):
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON")
        return self._conn

    def _init_schema(self):
        with self._lock:
            conn = self._connect()
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS proactive_settings (
                    user_id        TEXT PRIMARY KEY,
                    enabled        INTEGER NOT NULL DEFAULT 1,
                    max_per_day    INTEGER NOT NULL DEFAULT 3,
                    quiet_start    TEXT NOT NULL DEFAULT '23:00',
                    quiet_end      TEXT NOT NULL DEFAULT '07:00',
                    allow_topics   TEXT NOT NULL DEFAULT '[]',
                    block_topics   TEXT NOT NULL DEFAULT '[]',
                    auto_save      INTEGER NOT NULL DEFAULT 1,
                    require_confirm INTEGER NOT NULL DEFAULT 0,
                    paused         INTEGER NOT NULL DEFAULT 0,
                    updated_at     TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS proactive_questions (
                    qid            TEXT PRIMARY KEY,
                    user_id        TEXT NOT NULL,
                    question       TEXT NOT NULL,
                    why            TEXT,
                    topic          TEXT,
                    expected_update TEXT,
                    type           TEXT,
                    score          REAL,
                    score_parts    TEXT,
                    status         TEXT NOT NULL DEFAULT 'pending',
                    answer         TEXT,
                    created_at     TEXT NOT NULL,
                    asked_on       TEXT,
                    answered_at    TEXT,
                    ask_count      INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_pq_user
                    ON proactive_questions(user_id, status);
                CREATE INDEX IF NOT EXISTS idx_pq_topic
                    ON proactive_questions(user_id, topic);

                CREATE TABLE IF NOT EXISTS proactive_mutes (
                    mute_id     TEXT PRIMARY KEY,
                    user_id     TEXT NOT NULL,
                    topic       TEXT NOT NULL,
                    until_at    TEXT,
                    created_at  TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_mute_user
                    ON proactive_mutes(user_id, topic);
                """
            )
            # 2.2：认知缺口、生成来源、追问与确认流程需要的列；就地补齐，不重建表。
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(proactive_questions)")}
            for name, ddl in (
                ("gap_id", "TEXT"),
                ("parent_qid", "TEXT"),
                ("generated_by", "TEXT"),
                ("expires_at", "TEXT"),
                ("extraction", "TEXT"),
                ("feedback", "TEXT"),
                ("delivered_at", "TEXT"),
                ("evidence_ids", "TEXT NOT NULL DEFAULT '[]'"),
                ("claimed_at", "TEXT"),
                ("claimed_from", "TEXT"),
            ):
                if name not in cols:
                    conn.execute("ALTER TABLE proactive_questions ADD COLUMN %s %s"
                                 % (name, ddl))
            # A process crash must not leave a question permanently in
            # 'answering'. Recover only claims old enough that no healthy
            # request can still own them.
            cutoff = (datetime.now() - timedelta(minutes=15)).replace(
                microsecond=0).isoformat()
            conn.execute(
                "UPDATE proactive_questions SET status = CASE"
                " WHEN extraction IS NOT NULL AND extraction NOT IN ('', '{}')"
                " THEN 'pending_confirm' ELSE 'pending' END,"
                " claimed_at = NULL, claimed_from = NULL"
                " WHERE status = 'answering' AND"
                " (claimed_at IS NULL OR claimed_at < ?)",
                (cutoff,))
            conn.commit()

    # ------------------------------------------------------------------
    # 通用 duck-typing 降级调用
    # ------------------------------------------------------------------

    def _call_model(self, name, *args, **kwargs):
        if self.user_model is None:
            return None
        fn = getattr(self.user_model, name, None)
        if not callable(fn):
            return None
        try:
            return fn(*args, **kwargs)
        except Exception:
            return None

    def _call_memory(self, name, *args, **kwargs):
        if self.memory_store is None:
            return None
        fn = getattr(self.memory_store, name, None)
        if not callable(fn):
            return None
        try:
            return fn(*args, **kwargs)
        except Exception:
            return None

    # ------------------------------------------------------------------
    # 设置
    # ------------------------------------------------------------------

    @staticmethod
    def _coerce_settings(raw):
        s = dict(DEFAULT_SETTINGS)
        if not isinstance(raw, dict):
            return s
        for k, v in raw.items():
            if k not in _SETTING_KEYS:
                continue
            if k in ("allow_topics", "block_topics"):
                s[k] = [str(x) for x in (v or [])]
            elif k in ("enabled", "auto_save", "require_confirm", "paused"):
                s[k] = bool(v)
            elif k == "max_per_day":
                try:
                    s[k] = max(0, int(v))
                except (TypeError, ValueError):
                    s[k] = DEFAULT_SETTINGS["max_per_day"]
            else:
                s[k] = str(v)
        return s

    def settings(self):
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT * FROM proactive_settings WHERE user_id = ?",
                (self.user_id,),
            ).fetchone()
        if row is None:
            return dict(DEFAULT_SETTINGS)
        d = dict(row)
        for arr in ("allow_topics", "block_topics"):
            try:
                d[arr] = json.loads(d.get(arr) or "[]")
            except (ValueError, TypeError):
                d[arr] = []
        for b in ("enabled", "auto_save", "require_confirm", "paused"):
            d[b] = bool(d[b])
        d["max_per_day"] = int(d["max_per_day"])
        return self._coerce_settings(d)

    def update_settings(self, patch):
        patch = self._coerce_settings(patch or {})
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                INSERT INTO proactive_settings
                    (user_id, enabled, max_per_day, quiet_start, quiet_end,
                     allow_topics, block_topics, auto_save, require_confirm, paused,
                     updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    enabled = excluded.enabled,
                    max_per_day = excluded.max_per_day,
                    quiet_start = excluded.quiet_start,
                    quiet_end = excluded.quiet_end,
                    allow_topics = excluded.allow_topics,
                    block_topics = excluded.block_topics,
                    auto_save = excluded.auto_save,
                    require_confirm = excluded.require_confirm,
                    paused = excluded.paused,
                    updated_at = excluded.updated_at
                """,
                (
                    self.user_id, int(patch["enabled"]), patch["max_per_day"],
                    patch["quiet_start"], patch["quiet_end"],
                    json.dumps(patch["allow_topics"], ensure_ascii=False),
                    json.dumps(patch["block_topics"], ensure_ascii=False),
                    int(patch["auto_save"]), int(patch["require_confirm"]),
                    int(patch["paused"]), _now_iso(),
                ),
            )
            conn.commit()
        return self.settings()

    # ------------------------------------------------------------------
    # 评分
    # ------------------------------------------------------------------

    @staticmethod
    def _score(parts):
        p = parts
        score = (
            WEIGHTS["relevance"] * p["relevance"]
            + WEIGHTS["gain"] * p["gain"]
            + WEIGHTS["time"] * p["time"]
            + WEIGHTS["help"] * p["help"]
            - WEIGHTS["cost"] * p["cost"]
            - WEIGHTS["privacy"] * p["privacy"]
            - WEIGHTS["answered"] * p["answered"]
        )
        return round(max(0.0, min(1.0, score)), 4)

    def _already_asked(self, topic):
        """同主题是否已经被问过（answered / skipped）。"""
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                """
                SELECT COUNT(*) AS n FROM proactive_questions
                WHERE user_id = ? AND topic = ? AND status IN ('answered', 'skipped')
                """,
                (self.user_id, topic),
            ).fetchone()
        return row is not None and row["n"] > 0

    # ------------------------------------------------------------------
    # 候选来源
    # ------------------------------------------------------------------

    def _build_candidate(self, ctype, question, why, topic, expected_update, parts, now):
        parts = dict(parts)
        parts["answered"] = 1.0 if self._already_asked(topic) else 0.0
        score = self._score(parts)
        # 2.2：用户反馈只做小幅、可解释的修正，不改变规则权重本身。
        bias = 0.0
        if self.feedback is not None:
            try:
                bias = float(self.feedback.bias(topic, learning=self._learning_on()) or 0.0)
            except Exception:  # noqa: BLE001
                bias = 0.0
        if bias:
            score = round(max(0.0, min(1.0, score + bias)), 4)
        return {
            "id": _uid("q"),
            "question": question,
            "why": why,
            "topic": topic,
            "expected_update": expected_update or {},
            "score": score,
            "score_parts": parts,
            "type": ctype,
            "_created_at": _now_iso(now),
            "_feedback_bias": bias,
        }

    def _learning_on(self):
        try:
            return bool(getattr(self.feedback, "learning_enabled", True))
        except Exception:  # noqa: BLE001
            return True

    def _candidates_from_gaps(self, now):
        gaps = self._call_model("gaps") or []
        out = []
        for g in gaps:
            dim = g.get("dimension")
            topic = dim
            expected = {"dimension": dim, "key": g.get("key"), "label": g.get("question")}
            parts = dict(_SOURCE_PARTS["gap"])
            parts["gain"] = PRIORITY_BY_PRIORITY.get(g.get("priority"), 0.5)
            out.append(self._build_candidate(
                "gap", g.get("question", ""),
                "画像缺少 %s 维度的信息，需要主动补全" % dim,
                topic, expected, parts, now,
            ))
        return out

    def _candidates_from_stale(self, now):
        stale = self._call_model("stale", days=30) or []
        out = []
        for e in stale:
            dim = e.get("dimension")
            if dim == "goal_long":
                continue  # 长期目标单独走 long_goal 来源
            topic = dim
            expected = {"dimension": dim, "key": e.get("key")}
            question = "关于「%s」，最近有什么新的进展吗？" % e.get("key", dim)
            out.append(self._build_candidate(
                "stale", question,
                "这条画像已经超过 30 天没有更新，需要确认是否仍然成立",
                topic, expected, dict(_SOURCE_PARTS["stale"]), now,
            ))
        return out

    def _candidates_from_long_goals(self, now):
        stale = self._call_model("stale", days=30) or []
        out = []
        for e in stale:
            if e.get("dimension") != "goal_long":
                continue
            expected = {"dimension": "goal_long", "key": e.get("key")}
            out.append(self._build_candidate(
                "long_goal", "你的长期目标「%s」现在推进到哪一步了？" % e.get("key", ""),
                "长期目标 30 天以上未更新，需要跟进完成情况",
                "goal_long", expected,
                dict(_SOURCE_PARTS["long_goal"]), now,
            ))
        return out

    def _candidates_from_memory(self, now):
        out = []
        week_ago = (now or datetime.now()) - timedelta(days=7)
        since_iso = week_ago.replace(microsecond=0).isoformat()

        # 高频重复主题：7 天内同一主题 >=3 次
        listing = self._call_memory("list", types=None, status="active",
                                    limit=100, since=since_iso)
        items = []
        if isinstance(listing, dict):
            items = listing.get("items") or []
        elif isinstance(listing, list):
            items = listing

        topic_count = {}
        for it in items:
            if not isinstance(it, dict):
                continue
            entities = it.get("entities") or []
            if isinstance(entities, str):
                try:
                    entities = json.loads(entities)
                except (ValueError, TypeError):
                    entities = []
            topic = entities[0] if entities else (it.get("content") or "")[:12]
            topic = str(topic).strip()
            if topic:
                topic_count[topic] = topic_count.get(topic, 0) + 1

        for topic, cnt in topic_count.items():
            if cnt < 3:
                continue
            parts = dict(_SOURCE_PARTS["repeated_topic"])
            parts["relevance"] = min(1.0, 0.5 + 0.1 * cnt)
            out.append(self._build_candidate(
                "repeated_topic", "你最近多次提到「%s」，希望我重点记住它吗？" % topic,
                "近 7 天内该主题出现 %d 次，属于高频关注点" % cnt,
                topic, {"dimension": "interest_short", "key": topic},
                parts, now,
            ))

        # 未完成任务：task 类型超过 7 天未更新
        tasks = self._call_memory("list", types=["task"], status="active", limit=100)
        task_items = []
        if isinstance(tasks, dict):
            task_items = tasks.get("items") or []
        elif isinstance(tasks, list):
            task_items = tasks

        for it in task_items:
            if not isinstance(it, dict):
                continue
            updated = _parse_dt(it.get("updated_at") or it.get("created_at"))
            if updated is not None and updated >= week_ago:
                continue
            content = str(it.get("content") or it.get("memory_id") or "未命名任务")
            parts = dict(_SOURCE_PARTS["unfinished_task"])
            out.append(self._build_candidate(
                "unfinished_task", "任务「%s」最近还在推进吗？" % content[:30],
                "该任务超过 7 天未更新，可能已经搁置",
                "task:" + content[:12],
                {"dimension": "project", "key": content[:30]},
                parts, now,
            ))
        return out

    def generate_candidates(self, now=None):
        now = now or datetime.now()
        if now.tzinfo is not None:
            now = now.replace(tzinfo=None)
        raw = []
        raw += self._candidates_from_gaps(now)
        raw += self._candidates_from_stale(now)
        raw += self._candidates_from_long_goals(now)
        raw += self._candidates_from_memory(now)

        # 主题黑白名单 / 静音主题在候选生成阶段即过滤，select_next 仍会复核
        settings = self.settings()
        eligible = [c for c in raw if self._topic_allowed(c["topic"], settings)[0]]

        # 生成即落库为 pending（幂等）；返回队列里真实存在的记录
        persisted = self._persist_pending(eligible)
        persisted.sort(key=lambda r: r["score"], reverse=True)
        return [self._row_to_candidate(r) for r in persisted]

    def add_candidates(self, candidates):
        """接入外部（LLM/缺口）候选；仍走同一套指纹与落库逻辑。"""
        norm = []
        for c in candidates or []:
            if not isinstance(c, dict) or not c.get("question") or not c.get("topic"):
                continue
            parts = dict(c.get("score_parts") or _SOURCE_PARTS["gap"])
            parts.setdefault("answered", 1.0 if self._already_asked(c["topic"]) else 0.0)
            norm.append({
                "id": c.get("id") or _uid("q"),
                "question": str(c["question"])[:200],
                "why": str(c.get("why") or "")[:400],
                "topic": str(c["topic"])[:60],
                "expected_update": c.get("expected_update") or {},
                "score": float(c.get("score") if c.get("score") is not None
                               else self._score(parts)),
                "score_parts": parts,
                "type": c.get("type") or "understanding",
                "gap_id": c.get("gap_id"),
                "parent_qid": c.get("parent_qid"),
                "generated_by": c.get("generated_by") or "rules",
                "expires_at": c.get("expires_at"),
                "evidence_ids": [str(x) for x in (c.get("evidence_ids") or [])],
                "_created_at": c.get("created_at") or _now_iso(),
            })
        return [self._row_to_candidate(r) for r in self._persist_pending(norm)]

    def get_question(self, qid):
        return self._load_question(str(qid or ""))

    def recent_questions(self, days=30, limit=200):
        since = (datetime.now() - timedelta(days=days)).replace(microsecond=0).isoformat()
        with self._lock:
            rows = self._connect().execute(
                "SELECT * FROM proactive_questions WHERE user_id = ? AND created_at >= ?"
                " ORDER BY created_at DESC LIMIT ?",
                (self.user_id, since, int(limit))).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def claim_answer(self, qid, *, expected_status="pending"):
        """Atomic claim for answering or confirmation."""
        if expected_status not in ("pending", "pending_confirm"):
            raise ValueError("invalid claim status")
        with self._lock:
            conn = self._connect()
            cur = conn.execute(
                "UPDATE proactive_questions SET status = 'answering',"
                " claimed_at = ?, claimed_from = ?"
                " WHERE qid = ? AND user_id = ? AND status = ?",
                (_now_iso(), expected_status, qid, self.user_id, expected_status))
            conn.commit()
            return cur.rowcount > 0

    def release_answer(self, qid, *, status="pending"):
        with self._lock:
            conn = self._connect()
            conn.execute(
                "UPDATE proactive_questions SET status = ?,"
                " claimed_at = NULL, claimed_from = NULL"
                " WHERE qid = ? AND user_id = ? AND status = 'answering'",
                (status, qid, self.user_id))
            conn.commit()

    def set_extraction(self, qid, extraction, *, status="pending_confirm", answer=None):
        with self._lock:
            conn = self._connect()
            cur = conn.execute(
                "UPDATE proactive_questions SET extraction = ?, status = ?, answered_at = ?,"
                " answer = COALESCE(?, answer)"
                " WHERE qid = ? AND user_id = ? AND status IN ('pending', 'pending_confirm', 'answering')",
                (json.dumps(extraction or {}, ensure_ascii=False), status,
                 _now_iso(), answer, qid, self.user_id))
            conn.commit()
            return cur.rowcount > 0

    def mark_answered(self, qid, answer, *, extraction=None, status="answered"):
        """把问题收尾；幂等：只有 pending/pending_confirm 才会改变状态。"""
        with self._lock:
            conn = self._connect()
            cur = conn.execute(
                "UPDATE proactive_questions SET status = ?, answer = ?, answered_at = ?,"
                " extraction = COALESCE(?, extraction)"
                " WHERE qid = ? AND user_id = ? AND status IN ('pending', 'pending_confirm', 'answering')",
                (status, "" if answer is None else str(answer)[:8000], _now_iso(),
                 json.dumps(extraction, ensure_ascii=False) if extraction is not None else None,
                 qid, self.user_id))
            conn.commit()
            return cur.rowcount > 0

    def reopen_for_retry(self, qid):
        """保存失败时把 pending_confirm 退回 pending，允许安全重试。"""
        with self._lock:
            conn = self._connect()
            conn.execute(
                "UPDATE proactive_questions SET status = 'pending'"
                " WHERE qid = ? AND user_id = ? AND status = 'pending_confirm'",
                (qid, self.user_id))
            conn.commit()

    # ------------------------------------------------------------------
    # 过滤规则
    # ------------------------------------------------------------------

    def _muted_topics(self, now):
        now = now or datetime.now()
        if now.tzinfo is not None:
            now = now.replace(tzinfo=None)
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT topic, until_at FROM proactive_mutes WHERE user_id = ?",
                (self.user_id,),
            ).fetchall()
        active = set()
        for r in rows:
            until = _parse_dt(r["until_at"])
            # until_at 为 NULL 表示永久静音（2.1 起支持，不再用 3650 天近似）。
            if until is None or until >= now:
                active.add(r["topic"])
        return active

    @staticmethod
    def _topic_norm(topic):
        return re.sub(r"[\s\W_]+", "", str(topic or "").casefold())

    @classmethod
    def topic_matches(cls, left, right):
        """Conservative topic identity, not a semantic embedding.

        Exact normalization catches punctuation/spacing variants; a very high
        sequence ratio catches small rewrites. It deliberately does not claim
        to solve true synonymy (world model vs 世界模型); that needs an explicit
        alias or a human-reviewed mapping.
        """
        a, b = cls._topic_norm(left), cls._topic_norm(right)
        if not a or not b:
            return False
        if a == b:
            return True
        if min(len(a), len(b)) >= 3 and (a in b or b in a):
            return True
        return SequenceMatcher(None, a, b).ratio() >= 0.9

    def _topic_hit(self, topic, values):
        return any(self.topic_matches(topic, x) for x in (values or []))

    def _topic_allowed(self, topic, settings, now=None):
        if self._topic_hit(topic, settings["block_topics"]):
            return False, "blocked_topic"
        if settings["allow_topics"] and not self._topic_hit(topic, settings["allow_topics"]):
            return False, "not_in_allowlist"
        if self._topic_hit(topic, self._muted_topics(now or datetime.now())):
            return False, "muted_topic"
        if self.feedback is not None:
            try:
                cooling, until = self.feedback.cooling(
                    topic, now=now or datetime.now(), learning=self._learning_on())
            except Exception:  # noqa: BLE001
                cooling, until = False, None
            if cooling:
                return False, "feedback_cooldown"
        return True, "ok"

    def _in_quiet_hours(self, now, settings):
        start = _parse_hhmm(settings["quiet_start"])
        end = _parse_hhmm(settings["quiet_end"])
        if start is None or end is None or start == end:
            return False
        cur = now.hour * 60 + now.minute
        if start < end:  # 同日区间，如 01:00-06:00
            return start <= cur < end
        # 跨午夜，如 23:00-07:00：深夜或凌晨都算静默
        return cur >= start or cur < end

    def _asked_today_count(self, now):
        today = _today(now)
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                """
                SELECT COUNT(DISTINCT qid) AS n FROM proactive_questions
                WHERE user_id = ? AND asked_on = ?
                """,
                (self.user_id, today),
            ).fetchone()
        return row["n"] if row else 0

    # ------------------------------------------------------------------
    # 候选落库 / 队列
    # ------------------------------------------------------------------

    def _persist_pending(self, candidates):
        """把候选落库为 pending 记录，返回持久化后的行 dict 列表。

        幂等规则（指纹 = ``(user_id, topic, question)``）：
          - 指纹已存在且为 ``pending``：复用原行，只刷新评分 / 说明，不重复插入；
          - 指纹已存在且为 ``answered / skipped``：同一问题不再生成；
          - 不存在：插入新的 pending 行。
        """
        persisted = []
        with self._lock:
            conn = self._connect()
            for c in candidates:
                row = conn.execute(
                    """
                    SELECT qid, status, created_at FROM proactive_questions
                    WHERE user_id = ? AND topic = ? AND question = ?
                    """,
                    (self.user_id, c["topic"], c["question"]),
                ).fetchone()
                if row is not None:
                    if row["status"] in ("answered", "skipped"):
                        continue  # 已回答 / 已跳过的同一问题不再生成
                    # 复用既有 pending 行，刷新规则评分与说明
                    conn.execute(
                        """
                        UPDATE proactive_questions
                           SET why = ?, expected_update = ?, type = ?,
                               score = ?, score_parts = ?, gap_id = COALESCE(?, gap_id),
                               generated_by = COALESCE(?, generated_by),
                               expires_at = COALESCE(?, expires_at),
                               parent_qid = COALESCE(?, parent_qid),
                               evidence_ids = ?
                         WHERE qid = ? AND user_id = ?
                        """,
                        (
                            c["why"],
                            json.dumps(c["expected_update"], ensure_ascii=False),
                            c["type"], c["score"],
                            json.dumps(c["score_parts"], ensure_ascii=False),
                            c.get("gap_id"), c.get("generated_by"),
                            c.get("expires_at"), c.get("parent_qid"),
                            json.dumps(c.get("evidence_ids") or [], ensure_ascii=False),
                            row["qid"], self.user_id,
                        ),
                    )
                    fresh = conn.execute(
                        "SELECT * FROM proactive_questions WHERE qid = ?",
                        (row["qid"],),
                    ).fetchone()
                    persisted.append(self._row_to_dict(fresh))
                    continue

                conn.execute(
                    """
                    INSERT INTO proactive_questions
                        (qid, user_id, question, why, topic, expected_update, type,
                         score, score_parts, status, created_at, ask_count,
                         gap_id, parent_qid, generated_by, expires_at, evidence_ids)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, 0, ?, ?, ?, ?, ?)
                    """,
                    (
                        c["id"], self.user_id, c["question"], c["why"], c["topic"],
                        json.dumps(c["expected_update"], ensure_ascii=False),
                        c["type"], c["score"],
                        json.dumps(c["score_parts"], ensure_ascii=False),
                        c["_created_at"], c.get("gap_id"), c.get("parent_qid"),
                        c.get("generated_by"), c.get("expires_at"),
                        json.dumps(c.get("evidence_ids") or [], ensure_ascii=False),
                    ),
                )
                fresh = conn.execute(
                    "SELECT * FROM proactive_questions WHERE qid = ?",
                    (c["id"],),
                ).fetchone()
                persisted.append(self._row_to_dict(fresh))
            conn.commit()
        return persisted

    @staticmethod
    def _row_to_dict(row):
        d = dict(row)
        for arr in ("expected_update",):
            try:
                d[arr] = json.loads(d.get(arr) or "{}")
            except (ValueError, TypeError):
                d[arr] = {}
        try:
            d["score_parts"] = json.loads(d.get("score_parts") or "{}")
        except (ValueError, TypeError):
            d["score_parts"] = {}
        return d

    @staticmethod
    def _row_to_candidate(row):
        """持久化行 -> 对外候选 dict（带 id / created_at / why / expected_update /
        score / score_parts 等真实落库字段）。"""
        return {
            "id": row["qid"],
            "question": row["question"],
            "why": row["why"],
            "topic": row["topic"],
            "expected_update": row.get("expected_update") or {},
            "score": row["score"],
            "score_parts": row.get("score_parts") or {},
            "type": row["type"],
            "created_at": row["created_at"],
            "gap_id": row.get("gap_id"),
            "parent_qid": row.get("parent_qid"),
            "generated_by": row.get("generated_by"),
            "expires_at": row.get("expires_at"),
            "status": row.get("status"),
            "evidence_ids": _json_list(row.get("evidence_ids")),
        }

    @staticmethod
    def _row_to_queue_item(row):
        """队列条目对外形状：候选字段 + ``status``；``qid`` 作为兼容别名保留。

        前端 / 契约统一使用 ``id`` 取条目；``qid`` 仅为兼容旧调用方。
        """
        d = ProactiveEngine._row_to_dict(row)
        item = ProactiveEngine._row_to_candidate(d)
        item["status"] = d["status"]
        item["qid"] = d["qid"]
        for k in ("answer", "answered_at", "asked_on", "ask_count"):
            if k in d:
                item[k] = d[k]
        return item

    # ------------------------------------------------------------------
    # 对外：选下一个问题
    # ------------------------------------------------------------------

    def policy_status(self, now=None):
        """单一资格判断：所有入口（queue / next / 通知 / 聊天内提问）共用。

        返回 ``{"status": ..., "reason": ...}``，status 取值：
        enabled / disabled / paused / quiet_hours / daily_quota_exhausted。
        """
        now = now or datetime.now()
        if now.tzinfo is not None:
            now = now.replace(tzinfo=None)
        settings = self.settings()
        if not settings["enabled"]:
            return {"status": "disabled", "reason": "disabled"}
        if settings["paused"]:
            return {"status": "paused", "reason": "paused"}
        if self._in_quiet_hours(now, settings):
            return {"status": "quiet_hours", "reason": "quiet_hours"}
        if self._asked_today_count(now) >= settings["max_per_day"]:
            return {"status": "daily_quota_exhausted", "reason": "daily_quota_exhausted"}
        return {"status": "enabled", "reason": "ok"}

    def _candidate_ok(self, cand, now):
        """投递前的统一复核：过期、来源权限、主题与反馈冷却。"""
        exp = _parse_dt(cand.get("expires_at"))
        if exp is not None and exp < now:
            return False, "expired"
        created = _parse_dt(cand.get("created_at"))
        if created is not None and (now - created).days > 14:
            return False, "expired"
        if self.validator is not None:
            try:
                ok, reason = self.validator(cand)
            except Exception:  # noqa: BLE001 权限复核失败 → fail-closed
                return False, "provenance_unavailable"
            if not ok:
                return False, reason or "provenance_blocked"
        allowed, reason = self._topic_allowed(cand.get("topic"), self.settings(), now)
        if not allowed:
            return False, reason
        return True, "ok"

    def select_next(self, now=None):
        now = now or datetime.now()
        if now.tzinfo is not None:
            now = now.replace(tzinfo=None)
        settings = self.settings()

        policy = self.policy_status(now)
        if policy["status"] != "enabled":
            return {"candidate": None, "reason": policy["reason"]}

        candidates = self.generate_candidates(now)
        chosen, blocks = None, []
        for c in candidates:
            ok, reason = self._candidate_ok(c, now)
            if ok:
                chosen = c
                break
            blocks.append({"id": c.get("id"), "reason": reason})
        if chosen is None:
            return {"candidate": None, "reason": "no_eligible_candidate",
                    "blocked": blocks[:10]}

        row = self._load_question(chosen["id"])
        if row is None:
            return {"candidate": None, "reason": "no_eligible_candidate"}

        # 展示计数：同一问题一天内重复展示不重复占配额。
        already_today = row.get("asked_on") == _today(now)
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                UPDATE proactive_questions
                   SET asked_on = ?, delivered_at = ?,
                       ask_count = ask_count + ?
                 WHERE user_id = ? AND qid = ?
                """,
                (_today(now), _now_iso(now), 0 if already_today else 1,
                 self.user_id, row["qid"]),
            )
            conn.commit()
        fresh = self._load_question(row["qid"])
        cand = self._row_to_candidate(fresh)
        cand["already_delivered_today"] = already_today
        return {"candidate": cand, "reason": "ok"}

    # ------------------------------------------------------------------
    # 对外：回答 / 跳过 / 静音 / 队列
    # ------------------------------------------------------------------

    def _load_question(self, qid):
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT * FROM proactive_questions WHERE qid = ? AND user_id = ?",
                (qid, self.user_id),
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def answer(self, qid, answer_text, *, auto_save=None):
        question = self._load_question(qid)
        if question is None:
            raise KeyError("问题不存在或不属于当前用户: %s" % qid)

        # 幂等：已回答过的问题不重复写记忆、不重复同步画像
        if question["status"] == "answered":
            return {
                "saved_memory_ids": [],
                "profile_updates": [],
                "already_answered": True,
            }

        answer_text = "" if answer_text is None else str(answer_text)
        settings = self.settings()
        do_auto_save = settings["auto_save"] if auto_save is None else bool(auto_save)

        saved_memory_ids = []
        expected = question.get("expected_update") or {}
        dim = expected.get("dimension")
        key = expected.get("key")

        # 1) 回答转记忆候选（duck-typing；memory_store 缺失时优雅降级）
        if do_auto_save and answer_text.strip():
            mtype = DIM_TO_MEMORY_TYPE.get(dim, "semantic")
            entities = [question["topic"]] if question.get("topic") else None
            mem = self._call_memory(
                "add", mtype, answer_text,
                structured={"proactive_qid": qid, "topic": question.get("topic")},
                source="proactive", entities=entities,
                confidence=0.7, importance=0.6,
            )
            if isinstance(mem, dict):
                mid = mem.get("memory_id") or mem.get("id")
                if mid:
                    saved_memory_ids.append(mid)

        # 2) 同步用户模型（新增 / 更新维度条目）
        profile_updates = []
        if do_auto_save and dim and key and answer_text.strip():
            confirmed = not settings["require_confirm"]
            entry = self._call_model(
                "upsert", dim, key, answer_text,
                source="user", memory_ids=saved_memory_ids,
                confidence=0.7, confirmed=confirmed,
            )
            if isinstance(entry, dict):
                profile_updates.append(entry)

        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                UPDATE proactive_questions
                   SET status = 'answered', answer = ?, answered_at = ?
                 WHERE qid = ? AND user_id = ?
                """,
                (answer_text, _now_iso(), qid, self.user_id),
            )
            conn.commit()

        return {
            "saved_memory_ids": saved_memory_ids,
            "profile_updates": profile_updates,
            "already_answered": False,
        }

    def skip(self, qid):
        question = self._load_question(qid)
        if question is None:
            raise KeyError("问题不存在或不属于当前用户: %s" % qid)
        with self._lock:
            conn = self._connect()
            conn.execute(
                "UPDATE proactive_questions SET status = 'skipped' "
                "WHERE qid = ? AND user_id = ?",
                (qid, self.user_id),
            )
            conn.commit()
        return True

    def mute_topic(self, topic, days=30, *, permanent=False):
        """静音一个主题。

        ``permanent=True`` 时 ``until_at`` 落 NULL（真正的永久语义），
        不再用 3650 天近似；临时静音到期后由 ``_muted_topics`` 自动失效。
        """
        topic = str(topic).strip()
        if not topic:
            raise ValueError("topic 不能为空")
        if permanent:
            until = None
        else:
            try:
                days = max(1, int(days))
            except (TypeError, ValueError):
                days = 30
            until = (datetime.now() + timedelta(days=days)).replace(microsecond=0).isoformat()
        with self._lock:
            conn = self._connect()
            # 同主题已有静音时更新，不叠加多条互相矛盾的记录。
            row = conn.execute(
                "SELECT mute_id FROM proactive_mutes WHERE user_id = ? AND topic = ?"
                " ORDER BY created_at DESC LIMIT 1",
                (self.user_id, topic),
            ).fetchone()
            if row is not None:
                conn.execute(
                    "UPDATE proactive_mutes SET until_at = ? WHERE mute_id = ? AND user_id = ?",
                    (until, row["mute_id"], self.user_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO proactive_mutes (mute_id, user_id, topic, until_at, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (_uid("m"), self.user_id, topic, until, _now_iso()),
                )
            conn.commit()
        return True

    def unmute(self, *, mute_id=None, topic=None):
        """解除静音：按 mute_id 或 topic（服务端校验归属），返回解除条数。"""
        mute_id = str(mute_id or "").strip()
        topic = str(topic or "").strip()
        if not mute_id and not topic:
            raise ValueError("需要 mute_id 或 topic")
        with self._lock:
            conn = self._connect()
            if mute_id:
                cur = conn.execute(
                    "DELETE FROM proactive_mutes WHERE user_id = ? AND mute_id = ?",
                    (self.user_id, mute_id),
                )
            else:
                cur = conn.execute(
                    "DELETE FROM proactive_mutes WHERE user_id = ? AND topic = ?",
                    (self.user_id, topic),
                )
            conn.commit()
            return int(cur.rowcount or 0)

    def mutes(self, now=None):
        now = now or datetime.now()
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT * FROM proactive_mutes WHERE user_id = ? ORDER BY created_at ASC",
                (self.user_id,),
            ).fetchall()
        out = []
        for r in rows:
            d = self._row_to_dict(r)
            until = _parse_dt(d.get("until_at"))
            d["permanent"] = d.get("until_at") is None
            d["active"] = d["permanent"] or (until is not None and until >= now.replace(tzinfo=None))
            out.append(d)
        return out

    def export_state(self):
        with self._lock:
            conn = self._connect()
            questions = [self._row_to_dict(r) for r in conn.execute(
                "SELECT * FROM proactive_questions WHERE user_id = ? ORDER BY created_at ASC",
                (self.user_id,)).fetchall()]
            mutes = [self._row_to_dict(r) for r in conn.execute(
                "SELECT * FROM proactive_mutes WHERE user_id = ?", (self.user_id,)).fetchall()]
        return {"settings": self.settings(), "mutes": mutes, "questions": questions}

    def import_state(self, data, *, dry_run=False):
        """恢复设置/静音/问题；按 mute_id、qid 幂等，不覆盖已有行。"""
        data = data or {}
        counts = {"mutes": 0, "questions": 0}
        if isinstance(data.get("settings"), dict):
            if not dry_run:
                self.update_settings(data["settings"])
        with self._lock:
            conn = self._connect()
            for m in data.get("mutes") or []:
                if not isinstance(m, dict) or not m.get("topic"):
                    continue
                mid = m.get("mute_id") or _uid("m")
                if conn.execute("SELECT 1 FROM proactive_mutes WHERE mute_id = ?",
                                (mid,)).fetchone():
                    continue
                counts["mutes"] += 1
                if not dry_run:
                    conn.execute(
                        "INSERT INTO proactive_mutes (mute_id, user_id, topic, until_at, created_at)"
                        " VALUES (?, ?, ?, ?, ?)",
                        (mid, self.user_id, m["topic"], m.get("until_at"),
                         m.get("created_at") or _now_iso()))
            for q in data.get("questions") or []:
                if not isinstance(q, dict) or not q.get("question"):
                    continue
                qid = q.get("qid") or q.get("id") or _uid("q")
                if conn.execute("SELECT 1 FROM proactive_questions WHERE qid = ?",
                                (qid,)).fetchone():
                    continue
                counts["questions"] += 1
                if not dry_run:
                    conn.execute(
                        """INSERT INTO proactive_questions
                        (qid, user_id, question, why, topic, expected_update, type, score,
                         score_parts, status, answer, created_at, asked_on, answered_at, ask_count)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (qid, self.user_id, q["question"], q.get("why"), q.get("topic"),
                         json.dumps(q.get("expected_update") or {}, ensure_ascii=False),
                         q.get("type"), q.get("score"),
                         json.dumps(q.get("score_parts") or {}, ensure_ascii=False),
                         q.get("status") or "pending", q.get("answer"),
                         q.get("created_at") or _now_iso(), q.get("asked_on"),
                         q.get("answered_at"), int(q.get("ask_count") or 0)))
            if not dry_run:
                conn.commit()
        return counts

    def queue(self, now=None):
        """对外队列。

        - ``pending``：当前策略下用户真正可见、可回答的候选（暂停/静默/额度用尽
          时为空，已静音/禁用主题也被剔除）；
        - ``pending_all`` / ``blocked_pending``：内部候选与拦截原因，供审计与调试；
        - ``counts`` / ``policy``：与 ``/proactive/next`` 共用同一套判断。
        """
        now = now or datetime.now()
        if now.tzinfo is not None:
            now = now.replace(tzinfo=None)
        settings = self.settings()
        policy = self.policy_status(now)
        visible_policy = policy["status"] == "enabled"

        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT * FROM proactive_questions WHERE user_id = ? "
                "ORDER BY created_at ASC",
                (self.user_id,),
            ).fetchall()
        grouped = {"pending": [], "answered": [], "skipped": []}
        for r in rows:
            d = self._row_to_dict(r)
            grouped.setdefault(d["status"], []).append(self._row_to_queue_item(r))

        pending_all = grouped.get("pending", [])
        eligible, blocked = [], []
        for item in pending_all:
            if not visible_policy:
                blocked.append({**item, "block_reason": policy["reason"]})
                continue
            ok, reason = self._candidate_ok(item, now)
            if not ok:
                blocked.append({**item, "block_reason": reason})
                continue
            eligible.append(item)

        mutes = self.mutes(now)
        active_mutes = [m for m in mutes if m["active"]]
        return {
            "pending": eligible,
            "pending_all": pending_all,
            "blocked_pending": blocked,
            "answered": grouped.get("answered", []),
            "skipped": grouped.get("skipped", []),
            "muted": mutes,
            "counts": {
                "candidates_count": len(pending_all),
                "eligible_pending": len(eligible),
                "blocked_count": len(blocked),
                "answered": len(grouped.get("answered", [])),
                "skipped": len(grouped.get("skipped", [])),
                "muted": len(active_mutes),
            },
            "policy": policy,
        }
