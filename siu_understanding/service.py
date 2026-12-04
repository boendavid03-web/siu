# -*- coding: utf-8 -*-
"""主动理解服务：缺口 → 受控问题 → 回答提取 → 记忆/画像更新 → 反馈。

这个模块是 2.2 的编排层；它不绕过 ProactiveEngine 的确定性策略，也不绕过
ProvenancePolicy。所有模型调用都有预算、冷却、缓存和失败降级。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta

from siu_context.provenance import ProvenancePolicy, R_ERROR
from siu_user_model import DIMENSIONS

from .answer_extractor import AnswerExtractor, uncertainty
from .feedback import FeedbackStore
from .gaps import GapDetector, GapStore, GAP_TYPES
from .question_generator import QuestionGenerator, TOPICS

DEFAULT_SETTINGS = {
    "mode": "hybrid",              # rules | llm | hybrid
    "daily_llm_calls": 20,
    "max_questions_per_run": 2,
    "cooldown_minutes": 60,
    "llm_token_budget": 700,
    "allow_followup": True,
    "auto_extract": True,
    "feedback_learning": True,
    "auto_save": True,
    "require_confirm": False,
    # Off by default: opening the panel must not send personal context to a
    # remote model merely because the page was rendered.
    "auto_analyze": False,
}

_PRIORITY_GAIN = {"P0": 0.9, "P1": 0.7, "P2": 0.45}
_BASE_PARTS = {"relevance": 0.75, "gain": 0.8, "time": 0.6, "help": 0.7,
               "cost": 0.25, "privacy": 0.1, "answered": 0.0}


def _uid(prefix):
    return prefix + "_" + uuid.uuid4().hex


def _now_iso(now=None):
    dt = now if isinstance(now, datetime) else datetime.now()
    return dt.replace(microsecond=0).isoformat()


def _today(now=None):
    return (now or datetime.now()).date().isoformat()


class UnderstandingService:
    def __init__(self, db_path, user_id, *, engine, user_model, memory_store,
                 llm=None, now=None, llm_accepts_budget=False):
        if not user_id or not str(user_id).strip():
            raise ValueError("user_id 必填，不能为空")
        self.db_path = str(db_path)
        self.user_id = str(user_id)
        self.engine = engine
        self.um = user_model
        self.mem = memory_store
        self.llm = llm
        self.llm_accepts_budget = bool(llm_accepts_budget)
        self._lock = threading.RLock()
        self._conn = None
        self.gaps = GapStore(self.db_path, self.user_id)
        self.feedback = FeedbackStore(self.db_path, self.user_id)
        self.detector = GapDetector(user_model, memory_store, self.user_id)
        self.generator = QuestionGenerator(llm)
        self.extractor = AnswerExtractor(llm)
        self._init()
        # 把反馈与投递复核接到确定性策略层。
        try:
            engine.feedback = self.feedback
            self.feedback.learning_enabled = bool(self.settings()["feedback_learning"])
            engine.validator = self.validate_candidate
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    def _connect(self):
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def _init(self):
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with self._lock:
            conn = self._connect()
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS understanding_settings (
                    user_id       TEXT PRIMARY KEY,
                    mode          TEXT NOT NULL DEFAULT 'hybrid',
                    daily_llm_calls INTEGER NOT NULL DEFAULT 20,
                    max_questions_per_run INTEGER NOT NULL DEFAULT 2,
                    cooldown_minutes INTEGER NOT NULL DEFAULT 60,
                    llm_token_budget INTEGER NOT NULL DEFAULT 700,
                    allow_followup INTEGER NOT NULL DEFAULT 1,
                    auto_extract  INTEGER NOT NULL DEFAULT 1,
                    feedback_learning INTEGER NOT NULL DEFAULT 1,
                    auto_save     INTEGER NOT NULL DEFAULT 1,
                    require_confirm INTEGER NOT NULL DEFAULT 0,
                    auto_analyze   INTEGER NOT NULL DEFAULT 0,
                    updated_at    TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS understanding_llm_calls (
                    call_id    TEXT PRIMARY KEY,
                    user_id    TEXT NOT NULL,
                    day        TEXT NOT NULL,
                    purpose    TEXT NOT NULL,
                    tokens     INTEGER NOT NULL DEFAULT 0,
                    ok         INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_llm_user_day
                    ON understanding_llm_calls(user_id, day);
                CREATE TABLE IF NOT EXISTS understanding_runs (
                    run_id      TEXT PRIMARY KEY,
                    user_id     TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    trigger     TEXT,
                    result      TEXT NOT NULL DEFAULT '{}',
                    created_at  TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_run_user
                    ON understanding_runs(user_id, created_at);
                """
            )
            cols = {r["name"] for r in conn.execute(
                "PRAGMA table_info(understanding_settings)")}
            if "auto_analyze" not in cols:
                conn.execute(
                    "ALTER TABLE understanding_settings ADD COLUMN"
                    " auto_analyze INTEGER NOT NULL DEFAULT 0")
            conn.commit()

    # ------------------------------------------------------------------
    # 设置 / 预算
    # ------------------------------------------------------------------
    def settings(self):
        with self._lock:
            row = self._connect().execute(
                "SELECT * FROM understanding_settings WHERE user_id = ?",
                (self.user_id,)).fetchone()
        d = dict(DEFAULT_SETTINGS)
        if row:
            d.update(dict(row))
        for k in ("allow_followup", "auto_extract", "feedback_learning",
                  "auto_save", "require_confirm", "auto_analyze"):
            d[k] = bool(d.get(k))
        for k in ("daily_llm_calls", "max_questions_per_run", "cooldown_minutes",
                  "llm_token_budget"):
            try:
                d[k] = max(0, int(d.get(k)))
            except (TypeError, ValueError):
                d[k] = DEFAULT_SETTINGS[k]
        if d["mode"] not in ("rules", "llm", "hybrid"):
            d["mode"] = "hybrid"
        return d

    def update_settings(self, patch):
        cur = self.settings()
        for k, v in (patch or {}).items():
            if k not in DEFAULT_SETTINGS:
                continue
            if k == "mode" and v not in ("rules", "llm", "hybrid"):
                continue
            if k in ("allow_followup", "auto_extract", "feedback_learning",
                     "auto_save", "require_confirm", "auto_analyze"):
                cur[k] = bool(v)
            elif k in ("daily_llm_calls", "max_questions_per_run",
                       "cooldown_minutes", "llm_token_budget"):
                try:
                    cur[k] = max(0, int(v))
                except (TypeError, ValueError):
                    pass
            else:
                cur[k] = str(v)
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                INSERT INTO understanding_settings
                    (user_id, mode, daily_llm_calls, max_questions_per_run,
                     cooldown_minutes, llm_token_budget, allow_followup,
                     auto_extract, feedback_learning, auto_save, require_confirm,
                     auto_analyze, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET
                    mode = excluded.mode,
                    daily_llm_calls = excluded.daily_llm_calls,
                    max_questions_per_run = excluded.max_questions_per_run,
                    cooldown_minutes = excluded.cooldown_minutes,
                    llm_token_budget = excluded.llm_token_budget,
                    allow_followup = excluded.allow_followup,
                    auto_extract = excluded.auto_extract,
                    feedback_learning = excluded.feedback_learning,
                    auto_save = excluded.auto_save,
                    require_confirm = excluded.require_confirm,
                    auto_analyze = excluded.auto_analyze,
                    updated_at = excluded.updated_at
                """,
                (self.user_id, cur["mode"], cur["daily_llm_calls"],
                 cur["max_questions_per_run"], cur["cooldown_minutes"],
                 cur["llm_token_budget"], int(cur["allow_followup"]),
                 int(cur["auto_extract"]), int(cur["feedback_learning"]),
                 int(cur["auto_save"]), int(cur["require_confirm"]),
                 int(cur["auto_analyze"]), _now_iso()))
            conn.commit()
        try:
            self.feedback.learning_enabled = bool(cur["feedback_learning"])
        except Exception:  # noqa: BLE001
            pass
        return self.settings()

    def budget(self, now=None):
        day = _today(now)
        with self._lock:
            row = self._connect().execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(tokens),0) AS t"
                " FROM understanding_llm_calls WHERE user_id = ? AND day = ?",
                (self.user_id, day)).fetchone()
        limit = self.settings()["daily_llm_calls"]
        used = int(row["n"] if row else 0)
        return {"day": day, "used": used, "limit": limit,
                "remaining": max(0, limit - used),
                "tokens": int(row["t"] if row else 0)}

    def _llm_call(self, purpose, prompt, *, now=None):
        """Reserve a daily call before network I/O; failures also consume quota."""
        now = now or datetime.now()
        day = _today(now)
        call_id = _uid("c")
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                settings = self.settings()
                limit = settings["daily_llm_calls"]
                max_tokens = settings["llm_token_budget"]
                used = conn.execute(
                    "SELECT COUNT(*) FROM understanding_llm_calls"
                    " WHERE user_id = ? AND day = ?", (self.user_id, day)
                ).fetchone()[0]
                if used >= limit or max_tokens <= 0 or settings["mode"] == "rules":
                    raise RuntimeError("llm_budget_exhausted")
                # Estimate only; the provider's actual usage may differ.
                tokens = (len(prompt) + 2) // 3 + max_tokens
                conn.execute(
                    "INSERT INTO understanding_llm_calls"
                    " (call_id,user_id,day,purpose,tokens,ok,created_at)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (call_id, self.user_id, day, purpose, tokens, 0, _now_iso(now)))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        # Do not hold the SQLite write transaction during network I/O.
        if self.llm_accepts_budget:
            result = self.llm(prompt, max_tokens=max_tokens)
        else:
            result = self.llm(prompt)
        with self._lock:
            conn = self._connect()
            conn.execute("UPDATE understanding_llm_calls SET ok=1 WHERE call_id=? AND user_id=?",
                         (call_id, self.user_id))
            conn.commit()
        return result

    # ------------------------------------------------------------------
    # 来源权限
    # ------------------------------------------------------------------
    @staticmethod
    def _ids_of(row):
        out = []
        for x in (row or {}).get("memory_ids") or []:
            s = str(x or "").strip()
            if s:
                out.append(s)
        return out

    def _gap_evidence_allowed(self, gap, policy):
        """A gap may only reach the model while *all* of its memory evidence is usable.

        Generic ``missing`` gaps carry no memory evidence and stay valid. Any
        concrete ``changing / conflict / stale`` gap is dropped if even one
        source has since been disabled, deleted, superseded or type-blocked.
        The gap row is kept for the UI so the user can see why it is unavailable;
        only the outbound prompt is filtered.
        """
        ids = [str(x) for x in (gap.get("evidence_memory_ids") or []) if str(x).strip()]
        if not ids:
            return True
        try:
            rows = self._memory_rows(ids, policy)
        except Exception:  # noqa: BLE001
            return False
        return len(rows) == len(set(ids))

    def _memory_rows(self, ids, policy):
        """只返回当前允许使用的记忆行；任何异常都当作不可用。"""
        want = [x for x in dict.fromkeys(ids or []) if x]
        if not want or policy is None:
            return {}
        store = getattr(policy, "store", None)
        try:
            got = store.get_many(want) if store is not None else {}
        except Exception:  # noqa: BLE001
            return {}
        out = {}
        for mid, row in (got or {}).items():
            try:
                if policy.check_memory(row).allowed:
                    out[mid] = row
            except Exception:  # noqa: BLE001
                continue
        return out

    def _profile_entries(self, policy, limit=10):
        items = []
        try:
            items = self.um.list()["items"]
        except Exception:  # noqa: BLE001
            return []
        order = ["goal_long", "role", "project", "interest_long", "interest_short",
                 "goal_short", "interaction_pref"]
        items.sort(key=lambda e: (order.index(e["dimension"])
                                  if e.get("dimension") in order else 99,
                                  not e.get("confirmed")))
        out = []
        for e in items:
            if len(out) >= limit:
                break
            try:
                v = policy.check(e) if policy is not None else None
                if policy is not None and not v.allowed:
                    continue
            except Exception:  # noqa: BLE001
                continue
            out.append({
                "id": e.get("entry_id"), "kind": "profile",
                "dimension": e.get("dimension"),
                "label": "%s/%s" % (e.get("dimension"), e.get("key")),
                "text": str(e.get("value") or ""),
                "confirmed": bool(e.get("confirmed")),
                "memory_ids": self._ids_of(e),
            })
        return out

    def _context_entries(self, gaps, policy):
        ids = []
        for g in gaps:
            ids.extend(g.get("evidence_memory_ids") or [])
        rows = self._memory_rows(ids, policy)
        entries = []
        for mid, row in rows.items():
            entries.append({
                "id": mid, "kind": "memory",
                "label": str(row.get("memory_type") or "memory"),
                "text": str(row.get("content") or "")[:300],
                "sensitivity": row.get("sensitivity") or "normal",
                "memory_ids": [mid],
            })
        entries += [e for e in self._profile_entries(policy)
                    if e["dimension"] in ("goal_long", "goal_short", "interest_long",
                                          "role", "project")]
        return entries[:16]

    def validate_candidate(self, cand):
        """投递前复核：所有证据必须仍可用；已否认/已抑制的维度不得再问。"""
        policy = getattr(self, "_active_policy", None)
        if policy is None or not getattr(policy, "allow_memory", True):
            if cand.get("evidence_ids") or cand.get("generated_by") in ("llm", "follow_up"):
                return False, "provenance_unavailable"
            return True, "ok"
        try:
            ev = [str(x) for x in (cand.get("evidence_ids") or [])]
            if ev:
                store = getattr(policy, "store", None)
                rows = store.get_many(ev) if store is not None else {}
                for mid in ev:
                    row = (rows or {}).get(mid)
                    if row is None:
                        return False, "provenance_blocked"
                    # 每次都按最新行判定，不能复用生成时的缓存：
                    # 用户可能在问题生成后禁用/删除了来源。
                    if not policy.check_memory(row).allowed:
                        return False, "provenance_blocked"
            dim = str((cand.get("expected_update") or {}).get("dimension") or "")
            if dim:
                if dim not in DIMENSIONS:
                    return False, "bad_dimension"
                if self.um.is_suppressed(dim):
                    return False, "suppressed_dimension"
                key = str((cand.get("expected_update") or {}).get("key") or "")
                if key and self.um.is_denied(dim, key):
                    return False, "denied_profile"
        except Exception:  # noqa: BLE001 权限复核异常 → 不投递
            return False, "provenance_unavailable"
        return True, "ok"

    # ------------------------------------------------------------------
    # 缺口
    # ------------------------------------------------------------------
    def refresh_gaps(self, now=None, *, policy=None):
        detector = (self.detector if policy is None else
                    GapDetector(self.um, self.mem, self.user_id, policy=policy))
        found = detector.detect(now)
        persisted = []
        for g in found:
            try:
                persisted.append(self.gaps.upsert(g, now))
            except Exception:  # noqa: BLE001
                continue
        if policy is not None:
            persisted = [g for g in persisted
                         if self._gap_evidence_allowed(g, policy)]
        return persisted

    # ------------------------------------------------------------------
    # 分析 / 生成
    # ------------------------------------------------------------------
    def _fingerprint(self, gaps, policy):
        parts = [self.user_id, str(self.settings()["mode"])]
        parts += sorted("%s:%s:%s" % (g.get("gap_type"), g.get("topic"),
                                      len(g.get("evidence_ids") or [])) for g in gaps)
        try:
            items = self.um.list()["items"]
            parts.append(str(max([e.get("updated_at") or "" for e in items] or [""])))
        except Exception:  # noqa: BLE001
            pass
        return "|".join(parts)[:400]

    def _last_run(self, now):
        cd = self.settings()["cooldown_minutes"]
        if cd <= 0:
            return None
        cutoff = (now - timedelta(minutes=cd)).replace(microsecond=0).isoformat()
        with self._lock:
            row = self._connect().execute(
                "SELECT * FROM understanding_runs WHERE user_id = ? AND created_at >= ?"
                " ORDER BY created_at DESC LIMIT 1",
                (self.user_id, cutoff)).fetchone()
        return dict(row) if row else None

    def _save_run(self, fingerprint, trigger, result, now):
        with self._lock:
            conn = self._connect()
            conn.execute(
                "INSERT INTO understanding_runs (run_id, user_id, fingerprint, trigger,"
                " result, created_at) VALUES (?,?,?,?,?,?)",
                (_uid("r"), self.user_id, fingerprint, trigger,
                 json.dumps(result, ensure_ascii=False), _now_iso(now)))
            conn.commit()

    def analyze(self, policy, *, now=None, force=False, trigger="manual"):
        """识别缺口并生成候选。返回统计；模型不可用时自动降级到规则。"""
        now = now or datetime.now()
        if now.tzinfo is not None:
            now = now.replace(tzinfo=None)
        self._active_policy = policy
        settings = self.settings()
        stats = {"gaps": 0, "generated": 0, "persisted": 0,
                 "llm_called": False, "llm_error": "", "cached": False,
                 "rejected": [], "mode": "rules", "budget": self.budget(now)}
        # Never derive outbound gaps from an unrestricted local snapshot.
        if policy is None or not getattr(policy, "allow_memory", True):
            return stats
        open_gaps = self.refresh_gaps(now, policy=policy)
        stats["gaps"] = len(open_gaps)
        if not open_gaps:
            return stats

        fingerprint = self._fingerprint(open_gaps, policy)
        if not force:
            last = self._last_run(now)
            if last and last.get("fingerprint") == fingerprint:
                stats["cached"] = True
                try:
                    stats.update(json.loads(last.get("result") or "{}"))
                except (ValueError, TypeError):
                    pass
                stats["cached"] = True
                return stats

        entries = self._context_entries(open_gaps, policy)
        allowed_ids = [e["id"] for e in entries if e["kind"] == "memory"]
        mode = settings["mode"]
        use_llm = mode in ("llm", "hybrid") and self.llm is not None
        if use_llm and self.budget(now)["remaining"] <= 0:
            use_llm = False
        goal = next((e["text"] for e in entries
                     if e["kind"] == "profile" and e["dimension"] == "goal_long"), "")
        existing = [q.get("question") for q in self.engine.recent_questions(days=30)]
        # 默认不限定主题枚举：模型可以提出具体实体主题，但是否允许投递仍由
        # ProactiveEngine 的 allow/block/mute + 反馈冷却统一裁决。
        topics = None
        generator = QuestionGenerator(
            lambda prompt: self._llm_call("question_generation", prompt, now=now))
        questions, meta = generator.generate(
            open_gaps, entries, allowed_evidence_ids=allowed_ids,
            allowed_topics=topics, existing_questions=existing, goal=goal,
            max_questions=settings["max_questions_per_run"],
            use_llm=use_llm)
        if meta.get("llm_called"):
            stats["llm_called"] = True
            stats["llm_error"] = meta.get("error") or ""
            # Budget is reserved atomically before the provider is called.
        stats["mode"] = meta.get("mode", "rules")
        stats["rejected"] = meta.get("rejected") or []
        stats["generated"] = len(questions)

        to_add = []
        for q in questions:
            eu = q.get("expected_update") or {}
            dim, key = str(eu.get("dimension") or ""), str(eu.get("key") or "")
            if dim and (self.um.is_suppressed(dim)
                        or (key and self.um.is_denied(dim, key))):
                stats["rejected"].append({"question": q.get("question"),
                                          "reason": "suppressed_or_denied"})
                continue
            ev = [str(x) for x in (q.get("evidence_ids") or [])]
            if ev and policy is not None:
                try:
                    if not policy.check({"memory_ids": ev, "source": "memory"}).allowed:
                        stats["rejected"].append({"question": q.get("question"),
                                                  "reason": "provenance"})
                        continue
                except Exception:  # noqa: BLE001
                    stats["rejected"].append({"question": q.get("question"),
                                              "reason": "provenance_unavailable"})
                    continue
            allowed, reason = self.engine._topic_allowed(q.get("topic"),
                                                         self.engine.settings(), now)
            if not allowed:
                stats["rejected"].append({"question": q.get("question"),
                                          "reason": reason})
                continue
            dim = (q.get("expected_update") or {}).get("dimension")
            key = (q.get("expected_update") or {}).get("key") or ""
            if dim and (self.um.is_suppressed(dim) or
                        (key and self.um.is_denied(dim, key))):
                stats["rejected"].append({"question": q.get("question"),
                                          "reason": "suppressed_or_denied"})
                continue
            # 同主题 30 天内已经问过：即使措辞不同也先不重复，避免换句话再问一遍。
            if any(self.engine.topic_matches(r.get("topic"), q.get("topic"))
                   and str(r.get("status") or "") in ("pending", "answered", "skipped")
                   for r in self.engine.recent_questions(days=30)):
                stats["rejected"].append({"question": q.get("question"),
                                          "reason": "duplicate_topic"})
                continue
            gap = next((g for g in open_gaps if g.get("topic") == q.get("topic")),
                       open_gaps[0])
            parts = dict(_BASE_PARTS)
            parts["gain"] = _PRIORITY_GAIN.get(gap.get("priority"), 0.6)
            parts["answered"] = 1.0 if self.engine._already_asked(q.get("topic")) else 0.0
            score = self.engine._score(parts)
            if self.engine.feedback is not None:
                try:
                    score = round(max(0.0, min(1.0, score + float(
                        self.engine.feedback.bias(q.get("topic"), learning=True)))), 4)
                except Exception:  # noqa: BLE001
                    pass
            to_add.append({
                "question": q["question"], "why": q.get("why") or "",
                "topic": q.get("topic"), "expected_update": q.get("expected_update") or {},
                "type": "follow_up" if q.get("parent_qid") else "understanding",
                "score": score, "score_parts": parts,
                "generated_by": q.get("generated_by") or "llm",
                "gap_id": gap.get("gap_id"),
                "parent_qid": q.get("parent_qid"),
                "evidence_ids": ev,
                "expires_at": (now + timedelta(days=7)).replace(microsecond=0).isoformat(),
                "created_at": _now_iso(now),
            })
        persisted = self.engine.add_candidates(to_add)
        stats["persisted"] = len(persisted)
        gap_ids = [g["gap_id"] for g in open_gaps
                   if any(p.get("gap_id") == g["gap_id"] for p in persisted)]
        if gap_ids:
            self.gaps.mark_asked(gap_ids, now)
        stats["budget"] = self.budget(now)
        self._save_run(fingerprint, trigger, stats, now)
        return stats

    # ------------------------------------------------------------------
    # 回答 / 确认
    # ------------------------------------------------------------------
    def _persist_extraction(self, question, extraction, policy, now):
        saved, updates, skipped, errors = [], [], [], []
        qid = question["qid"]
        evidence = [str(x) for x in (question.get("evidence_ids") or [])]
        for i, m in enumerate(extraction.get("memory_candidates") or []):
            try:
                row = self.mem.add(
                    m["type"], m["content"], source="proactive",
                    external_id="proactive:%s:%d" % (qid, i),
                    structured={"proactive_qid": qid,
                                "gap_id": question.get("gap_id"),
                                "explicit": bool(m.get("explicit"))},
                    provenance={"origin": "user_answer",
                                "parents": evidence,
                                "question_id": qid,
                                "gap_id": question.get("gap_id")},
                    sensitivity=m.get("sensitivity") or "normal",
                    confidence=float(m.get("confidence") or 0.5),
                    importance=0.6, dedupe=True)
                mid = (row or {}).get("memory_id")
                if mid and mid not in saved:
                    saved.append(mid)
            except Exception as e:  # noqa: BLE001
                item = {"kind": "memory", "error": str(e)[:80]}
                skipped.append(item)
                errors.append(item)
        for p in extraction.get("profile_candidates") or []:
            dim, key, val = p.get("dimension"), p.get("key"), p.get("value")
            if dim not in DIMENSIONS or not key:
                continue
            existing = next((e for e in self.um.list(dim)["items"]
                             if e.get("key") == key), None)
            explicit = bool(p.get("explicit"))
            confirmed = bool(explicit and not p.get("temporary"))
            # 未确认推断不得覆盖已确认事实；保留冲突给用户看。
            if existing and existing.get("confirmed") and not confirmed:
                if str(existing.get("value") or "").strip() != str(val).strip():
                    skipped.append({"kind": "profile", "dimension": dim, "key": key,
                                    "reason": "confirmed_conflict",
                                    "existing": existing.get("value")})
                continue
            try:
                entry = self.um.upsert(
                    dim, key, val,
                    source="user" if confirmed else "inferred",
                    memory_ids=saved or evidence,
                    confidence=float(p.get("confidence") or (0.8 if confirmed else 0.45)),
                    confirmed=confirmed)
                if entry:
                    updates.append(entry)
            except Exception as e:  # noqa: BLE001
                item = {"kind": "profile", "error": str(e)[:80]}
                skipped.append(item)
                errors.append(item)
        return saved, updates, skipped, errors

    def answer(self, qid, text, policy, *, auto_save=None, now=None):
        now = now or datetime.now()
        self._active_policy = policy
        q = self.engine.get_question(qid)
        if q is None:
            raise KeyError("问题不存在或不属于当前用户: %s" % qid)
        settings = self.settings()
        if q["status"] == "answered":
            return {"saved_memory_ids": [], "profile_updates": [],
                    "already_answered": True, "status": "answered"}
        if q["status"] == "pending_confirm":
            try:
                ex = json.loads(q.get("extraction") or "{}")
            except (ValueError, TypeError):
                ex = {}
            return {"saved_memory_ids": [], "profile_updates": [],
                    "already_answered": False, "status": "pending_confirm",
                    "extraction": ex}
        # get_question returns a DB row: evidence_ids is JSON text, not a list.
        q = dict(q, evidence_ids=self.engine._row_to_candidate(q)["evidence_ids"])
        if q["evidence_ids"] and not self.validate_candidate(q)[0]:
            return {"saved_memory_ids": [], "profile_updates": [],
                    "already_answered": False, "status": "blocked",
                    "saved": False, "reason": "provenance_blocked"}
        if not self.engine.claim_answer(qid):
            fresh = self.engine.get_question(qid)
            return {"saved_memory_ids": [], "profile_updates": [],
                    "already_answered": bool(fresh and fresh["status"] == "answered"),
                    "status": (fresh or {}).get("status") or "conflict"}
        text = "" if text is None else str(text).strip()[:2000]
        do_save = settings["auto_save"] and (auto_save is None or bool(auto_save))
        try:
            if not do_save or policy is None or not getattr(policy, "allow_memory", True):
                self.engine.mark_answered(qid, text, status="answered")
                return {"saved_memory_ids": [], "profile_updates": [],
                        "already_answered": False, "status": "answered",
                        "saved": False, "reason": "auto_save_off"}
            if not settings["auto_extract"]:
                self.engine.mark_answered(qid, text, status="answered")
                return {"saved_memory_ids": [], "profile_updates": [],
                        "already_answered": False, "status": "answered",
                        "saved": False, "reason": "auto_extract_off"}

            allowed = [str(x) for x in (q.get("evidence_ids") or [])]
            if policy is not None and allowed:
                allowed = [x for x in allowed
                           if x in self._memory_rows([x], policy)]
            eu = q.get("expected_update") or {}
            extractor = AnswerExtractor(
                lambda prompt: self._llm_call("answer_extraction", prompt, now=now))
            extraction = extractor.extract(
                q.get("question") or "", text,
                allowed_evidence_ids=allowed,
                dimension=eu.get("dimension"), key=eu.get("key"),
                use_llm=(settings["mode"] in ("llm", "hybrid") and self.llm is not None
                         and policy is not None and getattr(policy, "allow_memory", True)
                         and self.budget(now)["remaining"] > 0),
                max_items=3)
            extraction.pop("_meta", None)

            if settings["require_confirm"]:
                self.engine.set_extraction(qid, extraction, status="pending_confirm", answer=text)
                return {"saved_memory_ids": [], "profile_updates": [],
                        "already_answered": False, "status": "pending_confirm",
                        "extraction": extraction, "requires_confirm": True}

            saved, updates, skipped, errors = self._persist_extraction(q, extraction, policy, now)
            if errors:
                # Never report a successful save when a memory/profile write
                # actually failed. Keep the question retryable; already-written
                # rows are idempotent via external_id.
                self.engine.release_answer(qid, status="pending")
                return {"saved_memory_ids": saved, "profile_updates": updates,
                        "already_answered": False, "status": "save_failed",
                        "saved": False, "reason": "save_failed",
                        "errors": errors, "skipped": skipped}
            self.engine.mark_answered(qid, text, extraction=extraction, status="answered")

            for gid in (extraction.get("resolved_gaps") or []):
                self.gaps.resolve(gid, "answered")
            if q.get("gap_id"):
                self.gaps.resolve(q["gap_id"], "answered")

            follow = None
            refuses = bool(__import__("re").search(
                r"(不想|别问|不要问|不想聊|跳过|到此为止|结束这个话题)", text))
            if (not refuses and settings["allow_followup"]
                    and extraction.get("follow_up_candidate")
                    and not q.get("parent_qid")
                    and self.engine.policy_status(now)["status"] == "enabled"):
                fc = extraction["follow_up_candidate"]
                ev = [x for x in (fc.get("evidence_ids") or [])
                      if policy is None or policy.check(
                          {"memory_ids": [x], "source": "memory"}).allowed]
                ev = list(dict.fromkeys(ev + saved))[:6]
                if ev:
                    fc = dict(fc, gap_id=q.get("gap_id"), parent_qid=qid,
                              generated_by="follow_up", evidence_ids=ev,
                              expires_at=(now + timedelta(days=3)).replace(
                                  microsecond=0).isoformat())
                    added = self.engine.add_candidates([fc])
                    follow = added[0] if added else None
            return {
                "saved_memory_ids": saved,
                "profile_updates": updates,
                "skipped": skipped,
                "already_answered": False,
                "status": "answered",
                "saved": True,
                "uncertain": uncertainty(text)[0],
                "follow_up": follow,
            }
        except Exception:
            self.engine.release_answer(qid, status="pending")
            raise

    def confirm(self, qid, policy, *, accept=None, now=None):
        """用户确认待保存的提取结果；accept=False 表示丢弃。"""
        now = now or datetime.now()
        q = self.engine.get_question(qid)
        if q is None:
            raise KeyError("问题不存在或不属于当前用户: %s" % qid)
        if q["status"] != "pending_confirm":
            return {"ok": False, "reason": "not_pending_confirm",
                    "status": q["status"]}
        q = dict(q, evidence_ids=self.engine._row_to_candidate(q)["evidence_ids"])
        self._active_policy = policy
        if accept is not False and q["evidence_ids"] and not self.validate_candidate(q)[0]:
            return {"ok": False, "reason": "provenance_blocked", "status": q["status"]}
        if accept is not True and accept is not False:
            return {"ok": False, "reason": "explicit_confirmation_required"}
        if accept is True and (not self.settings()["auto_save"] or policy is None
                               or not getattr(policy, "allow_memory", True)):
            return {"ok": False, "reason": "saving_disabled"}
        if not self.engine.claim_answer(qid, expected_status="pending_confirm"):
            return {"ok": False, "reason": "confirmation_in_progress"}
        try:
            if accept is False:
                self.engine.mark_answered(qid, q.get("answer") or "",
                                          extraction={}, status="answered")
                return {"ok": True, "discarded": True}
            try:
                ex = json.loads(q.get("extraction") or "{}")
            except (ValueError, TypeError):
                ex = {}
            saved, updates, skipped, errors = self._persist_extraction(q, ex, policy, now)
            if errors:
                self.engine.release_answer(qid, status="pending_confirm")
                return {"ok": False, "reason": "save_failed", "status": "pending_confirm",
                        "saved_memory_ids": saved, "profile_updates": updates,
                        "errors": errors, "skipped": skipped}
            self.engine.mark_answered(qid, q.get("answer") or "", extraction=ex,
                                      status="answered")
            return {"ok": True, "saved_memory_ids": saved, "profile_updates": updates,
                    "skipped": skipped}
        except Exception:
            self.engine.release_answer(qid, status="pending_confirm")
            raise

    # ------------------------------------------------------------------
    # 反馈 / 状态
    # ------------------------------------------------------------------
    def feedback_on(self, qid, verdict, note=None):
        q = self.engine.get_question(qid)
        if q is None:
            raise KeyError("问题不存在或不属于当前用户: %s" % qid)
        res = self.feedback.add(qid, q.get("topic") or "general", verdict,
                                gap_type=q.get("type"), note=note)
        with self._lock:
            conn = self._connect()
            conn.execute(
                "UPDATE proactive_questions SET feedback = ?"
                " WHERE qid = ? AND user_id = ?",
                (verdict, qid, self.user_id))
            conn.commit()
        if verdict == "mute_topic":
            self.engine.mute_topic(q.get("topic") or "", permanent=True)
        return res

    def state(self, policy, now=None):
        now = now or datetime.now()
        self._active_policy = policy
        gaps = self.gaps.list(limit=50)
        for g in gaps:
            ids = [str(x) for x in (g.get("evidence_memory_ids") or [])]
            if not ids:
                g["evidence_available"] = True
            else:
                g["evidence_available"] = bool(self._memory_rows(ids, policy))
            if not g["evidence_available"]:
                # Do not keep rendering a stale description that may quote a
                # now-disabled memory. Keep the row/type visible, redact text.
                g["blocked"] = True
                g["description"] = "该缺口的来源已不可用，暂不参与分析"
                g["evidence_summary"] = ""
        try:
            hist = self.um.history(since=(now - timedelta(days=30)).isoformat()) or []
        except Exception:  # noqa: BLE001
            hist = []
        active = {}
        try:
            active = {e["entry_id"]: e for e in self.um.list(include_deleted=True)["items"]}
        except Exception:  # noqa: BLE001
            active = {}
        recent, corrections = [], []
        for h in reversed(hist):
            snap = h.get("snapshot") or {}
            if h.get("action") == "correct":
                corrections.append({
                    "entry_id": h.get("entry_id"),
                    "dimension": snap.get("dimension"),
                    "key": snap.get("key"),
                    "old_value": h.get("old_value"),
                    "new_value": (active.get(h.get("entry_id")) or {}).get("value"),
                    "at": h.get("created_at"),
                })
            if h.get("action") in ("upsert", "confirm", "correct") and len(recent) < 10:
                e = active.get(h.get("entry_id")) or {}
                recent.append({
                    "entry_id": h.get("entry_id"), "action": h.get("action"),
                    "dimension": e.get("dimension") or snap.get("dimension"),
                    "key": e.get("key") or snap.get("key"),
                    "value": e.get("value") or h.get("old_value"),
                    "confirmed": bool(e.get("confirmed")),
                    "at": h.get("created_at"),
                })
        uncertain = []
        try:
            uncertain = [e for e in self.um.list()["items"] if not e.get("confirmed")][:10]
        except Exception:  # noqa: BLE001
            pass
        return {
            "settings": self.settings(),
            "gaps": gaps,
            "gaps_by_type": {t: sum(1 for g in gaps if g["gap_type"] == t)
                             for t in GAP_TYPES},
            "understanding": {
                "recent": recent,
                "uncertain": uncertain,
                "corrections": corrections[:10],
                "denied": self.um.denied()[:20],
                "suppressed": self.um.suppressions(),
            },
            "feedback": {"stats": self.feedback.stats(),
                         "recent": self.feedback.list(limit=20)},
            "questions": self.engine.recent_questions(days=14, limit=50),
            "budget": self.budget(now),
        }
