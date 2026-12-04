# -*- coding: utf-8 -*-
"""认知缺口（Understanding Gap）存储与检测。

缺口不是“画像维度为空”的同义词。支持七类：

missing / uncertain / stale / conflict / changing / unfinished / unexplored

每条缺口都带 ``evidence_ids``（真实记忆 ID / 画像条目 ID）与
``evidence_memory_ids``（其中属于记忆库的 ID），供问题生成与权限校验使用。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta

GAP_TYPES = (
    "missing", "uncertain", "stale", "conflict",
    "changing", "unfinished", "unexplored",
)

_PRIORITY = {"missing": "P1", "uncertain": "P1", "stale": "P2", "conflict": "P0",
             "changing": "P1", "unfinished": "P1", "unexplored": "P2"}


def _uid(prefix):
    return prefix + "_" + uuid.uuid4().hex


def _now_iso(now=None):
    dt = now if isinstance(now, datetime) else datetime.now()
    return dt.replace(microsecond=0).isoformat()


def _parse_dt(s):
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s))
        return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt
    except ValueError:
        return None


def _entities(row):
    raw = row.get("entities") if isinstance(row, dict) else None
    if not raw and isinstance(row, dict):
        raw = row.get("related_entities")
    if not raw and isinstance(row, dict):
        raw = ((row.get("structured") or row.get("structured_data") or {})
               .get("entities"))
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            raw = []
    return [str(x).strip() for x in (raw or []) if str(x).strip()]


class GapStore:
    """按 user_id 隔离的缺口表。"""

    def __init__(self, db_path, user_id):
        if not user_id or not str(user_id).strip():
            raise ValueError("user_id 必填，不能为空")
        self.db_path = str(db_path)
        self.user_id = str(user_id)
        self._lock = threading.RLock()
        self._conn = None
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._init()

    def _connect(self):
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def _init(self):
        with self._lock:
            conn = self._connect()
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS understanding_gaps (
                    gap_id            TEXT PRIMARY KEY,
                    user_id           TEXT NOT NULL,
                    gap_type          TEXT NOT NULL,
                    topic             TEXT NOT NULL,
                    dimension         TEXT,
                    key               TEXT NOT NULL DEFAULT '',
                    description       TEXT NOT NULL DEFAULT '',
                    evidence_ids      TEXT NOT NULL DEFAULT '[]',
                    evidence_memory_ids TEXT NOT NULL DEFAULT '[]',
                    evidence_summary  TEXT NOT NULL DEFAULT '',
                    confidence        REAL NOT NULL DEFAULT 0.5,
                    priority          TEXT NOT NULL DEFAULT 'P2',
                    status            TEXT NOT NULL DEFAULT 'open',
                    last_asked_at     TEXT,
                    created_at        TEXT NOT NULL,
                    updated_at        TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS uq_gap_open
                    ON understanding_gaps(user_id, gap_type, topic, key)
                    WHERE status = 'open';
                CREATE INDEX IF NOT EXISTS idx_gap_user
                    ON understanding_gaps(user_id, status);
                """
            )
            conn.commit()

    @staticmethod
    def _row(row):
        d = dict(row)
        for k in ("evidence_ids", "evidence_memory_ids"):
            try:
                d[k] = json.loads(d.get(k) or "[]")
            except (ValueError, TypeError):
                d[k] = []
        d["confidence"] = float(d.get("confidence") or 0.0)
        return d

    def upsert(self, gap, now=None):
        """按 (gap_type, topic, key) 幂等写入一条 open 缺口。"""
        gtype = str(gap.get("gap_type") or "")
        if gtype not in GAP_TYPES:
            raise ValueError("未知 gap_type: %r" % gtype)
        topic = str(gap.get("topic") or "").strip()[:60]
        if not topic:
            raise ValueError("gap.topic 不能为空")
        key = str(gap.get("key") or "")[:80]
        ev = [str(x) for x in (gap.get("evidence_ids") or []) if str(x).strip()]
        ev_mem = [str(x) for x in (gap.get("evidence_memory_ids") or []) if str(x).strip()]
        now_iso = _now_iso(now)
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT gap_id, created_at FROM understanding_gaps"
                " WHERE user_id = ? AND gap_type = ? AND topic = ? AND key = ?"
                " AND status = 'open'",
                (self.user_id, gtype, topic, key),
            ).fetchone()
            if row is not None:
                conn.execute(
                    """
                    UPDATE understanding_gaps
                       SET dimension = ?, description = ?, evidence_ids = ?,
                           evidence_memory_ids = ?, evidence_summary = ?,
                           confidence = ?, priority = ?, updated_at = ?
                     WHERE gap_id = ? AND user_id = ?
                    """,
                    (gap.get("dimension"), gap.get("description") or "",
                     json.dumps(ev, ensure_ascii=False),
                     json.dumps(ev_mem, ensure_ascii=False),
                     gap.get("evidence_summary") or "",
                     float(gap.get("confidence") or 0.5),
                     gap.get("priority") or _PRIORITY.get(gtype, "P2"),
                     now_iso, row["gap_id"], self.user_id),
                )
                gid = row["gap_id"]
            else:
                gid = _uid("g")
                conn.execute(
                    """
                    INSERT INTO understanding_gaps
                        (gap_id, user_id, gap_type, topic, dimension, key, description,
                         evidence_ids, evidence_memory_ids, evidence_summary, confidence,
                         priority, status, created_at, updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'open', ?, ?)
                    """,
                    (gid, self.user_id, gtype, topic, gap.get("dimension"), key,
                     gap.get("description") or "", json.dumps(ev, ensure_ascii=False),
                     json.dumps(ev_mem, ensure_ascii=False),
                     gap.get("evidence_summary") or "",
                     float(gap.get("confidence") or 0.5),
                     gap.get("priority") or _PRIORITY.get(gtype, "P2"),
                     now_iso, now_iso),
                )
            conn.commit()
            return self.get(gid)

    def get(self, gap_id):
        with self._lock:
            row = self._connect().execute(
                "SELECT * FROM understanding_gaps WHERE gap_id = ? AND user_id = ?",
                (gap_id, self.user_id)).fetchone()
        return self._row(row) if row else None

    def list(self, status="open", limit=100):
        sql = "SELECT * FROM understanding_gaps WHERE user_id = ?"
        params = [self.user_id]
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += (" ORDER BY CASE priority WHEN 'P0' THEN 0 WHEN 'P1' THEN 1 ELSE 2 END,"
                " confidence DESC, updated_at DESC LIMIT ?")
        params.append(int(limit))
        with self._lock:
            rows = self._connect().execute(sql, params).fetchall()
        return [self._row(r) for r in rows]

    def resolve(self, gap_id, reason=None):
        with self._lock:
            conn = self._connect()
            cur = conn.execute(
                "UPDATE understanding_gaps SET status = 'resolved', updated_at = ?"
                " WHERE gap_id = ? AND user_id = ? AND status = 'open'",
                (_now_iso(), gap_id, self.user_id))
            conn.commit()
            return cur.rowcount > 0

    def mark_asked(self, gap_ids, now=None):
        ids = [str(x) for x in (gap_ids or []) if x]
        if not ids:
            return 0
        stamp = _now_iso(now)
        with self._lock:
            conn = self._connect()
            n = 0
            for gid in ids:
                cur = conn.execute(
                    "UPDATE understanding_gaps SET last_asked_at = ?, updated_at = ?"
                    " WHERE gap_id = ? AND user_id = ?",
                    (stamp, stamp, gid, self.user_id))
                n += int(cur.rowcount or 0)
            conn.commit()
            return n


class GapDetector:
    """从真实记录中识别缺口。只读，不写缺口表（由 service 决定是否落库）。"""

    def __init__(self, user_model, memory_store, user_id, *, policy=None):
        self.um = user_model
        self.mem = memory_store
        self.user_id = str(user_id)
        self.policy = policy

    def _allowed(self, row, *, memory=False):
        if self.policy is None:
            return True  # local-only inspection; outbound service always supplies policy
        try:
            verdict = self.policy.check_memory(row) if memory else self.policy.check(row)
            return verdict.allowed
        except Exception:
            return False

    def _memories(self, since=None, limit=1000):
        if self.mem is None:
            return []
        try:
            got = self.mem.list(status="active", limit=limit, since=since)
        except TypeError:
            try:
                got = self.mem.list(status="active", limit=limit)
            except Exception:  # noqa: BLE001
                return []
        except Exception:  # noqa: BLE001
            return []
        if isinstance(got, dict):
            got = got.get("items") or []
        return [x for x in got if isinstance(x, dict) and self._allowed(x, memory=True)]

    def _profile(self):
        try:
            return [e for e in (self.um.list() or {}).get("items") or []
                    if self._allowed(e)]
        except Exception:  # noqa: BLE001
            return []

    def _suppressed(self):
        try:
            return set(self.um.suppressed_dimensions())
        except Exception:  # noqa: BLE001
            return set()

    def _denied_keys(self):
        try:
            return {(d.get("dimension"), d.get("key")) for d in self.um.denied()}
        except Exception:  # noqa: BLE001
            return set()

    def detect(self, now=None):
        now = now or datetime.now()
        if now.tzinfo is not None:
            now = now.replace(tzinfo=None)
        gaps = []
        gaps += self._missing(now)
        gaps += self._uncertain(now)
        gaps += self._stale(now)
        gaps += self._conflict(now)
        gaps += self._changing(now)
        gaps += self._unfinished(now)
        gaps += self._unexplored(now)
        seen, out = set(), []
        for g in gaps:
            k = (g["topic"], g.get("key") or "")
            if k in seen:
                continue
            seen.add(k)
            out.append(g)
        return out

    def _missing(self, now):
        suppressed = self._suppressed()
        denied = self._denied_keys()
        try:
            raw = self.um.gaps() or []
        except Exception:  # noqa: BLE001
            raw = []
        goals = [e for e in self._profile() if e.get("dimension") == "goal_long"]
        out = []
        for g in raw:
            dim = g.get("dimension")
            if not dim or dim in suppressed:
                continue
            if (dim, g.get("key") or "") in denied:
                continue
            relevant = {"role", "interest_long", "project", "goal_short", "goal_long"}
            priority = g.get("priority") or "P2"
            if goals and dim in relevant:
                priority = "P1" if priority == "P2" else priority
            desc = "画像维度 %s 还没有任何记录" % dim
            if goals:
                desc += "；用户已有长期目标，这一维会直接影响后续建议"
            out.append({
                "gap_type": "missing", "topic": dim, "dimension": dim,
                "key": "missing:" + dim, "description": desc,
                "evidence_ids": [e.get("entry_id") for e in goals if e.get("entry_id")],
                "evidence_memory_ids": [],
                "evidence_summary": "；".join(str(e.get("value"))[:80] for e in goals[:2]),
                "confidence": 0.9, "priority": priority,
            })
        return out

    def _uncertain(self, now):
        out = []
        for e in self._profile():
            if e.get("confirmed") or float(e.get("confidence") or 0) >= 0.65:
                continue
            mids = [str(x) for x in (e.get("memory_ids") or [])]
            if not mids:
                continue
            out.append({
                "gap_type": "uncertain", "topic": e.get("dimension"),
                "dimension": e.get("dimension"), "key": str(e.get("key") or "")[:80],
                "description": "画像里有一条未确认推断：%s" % str(e.get("value"))[:80],
                "evidence_ids": mids + [e.get("entry_id")],
                "evidence_memory_ids": mids,
                "evidence_summary": str(e.get("value"))[:120],
                "confidence": float(e.get("confidence") or 0.4),
                "priority": "P1",
            })
        return out

    def _stale(self, now):
        try:
            rows = [e for e in self.um.stale(days=45, now=now) or []
                    if self._allowed(e)]
        except Exception:  # noqa: BLE001
            rows = []
        out = []
        for e in rows:
            mids = [str(x) for x in (e.get("memory_ids") or [])]
            out.append({
                "gap_type": "stale", "topic": e.get("dimension"),
                "dimension": e.get("dimension"), "key": str(e.get("key") or "")[:80],
                "description": "画像「%s」超过 45 天未更新，可能已过时" % str(e.get("key") or ""),
                "evidence_ids": mids + [e.get("entry_id")],
                "evidence_memory_ids": mids,
                "evidence_summary": str(e.get("value"))[:120],
                "confidence": 0.55, "priority": "P2",
            })
        return out

    def _conflict(self, now):
        """用户纠正过的条目：旧值与新值之间存在真实冲突，值得确认现状。"""
        try:
            hist = self.um.history(since=(now - timedelta(days=45)).isoformat()) or []
        except Exception:  # noqa: BLE001
            hist = []
        active = {e.get("entry_id"): e for e in self._profile()}
        out, seen = [], set()
        for h in hist:
            if h.get("action") != "correct":
                continue
            e = active.get(h.get("entry_id"))
            if not e or e.get("entry_id") in seen:
                continue
            seen.add(e.get("entry_id"))
            mids = [str(x) for x in (e.get("memory_ids") or [])]
            out.append({
                "gap_type": "conflict", "topic": e.get("dimension"),
                "dimension": e.get("dimension"), "key": str(e.get("key") or "")[:80],
                # Historical old_value has no independently verified provenance.
                "description": "该条目被用户纠正过，需要确认现在仍然成立",
                "evidence_ids": mids + [e.get("entry_id")],
                "evidence_memory_ids": mids,
                "evidence_summary": str(e.get("value"))[:120],
                "confidence": 0.8, "priority": "P0",
            })
        return out

    def _changing(self, now):
        """近 14 天与之前 30 天的实体分布变化：只能作为需要确认的假设。"""
        recent = self._memories(since=(now - timedelta(days=14)).isoformat(), limit=600)
        older = self._memories(since=(now - timedelta(days=44)).isoformat(), limit=600)
        old_cut = now - timedelta(days=14)
        old_items = [r for r in older
                     if (_parse_dt(r.get("created_at")) or now) < old_cut]

        def count(items):
            c, by_topic = {}, {}
            for r in items:
                for ent in _entities(r):
                    c[ent] = c.get(ent, 0) + 1
                    by_topic.setdefault(ent, []).append(r.get("memory_id"))
            return c, by_topic

        rc, rmap = count(recent)
        oc, _ = count(old_items)
        out = []
        for topic, n in sorted(rc.items(), key=lambda kv: -kv[1])[:6]:
            if n < 3:
                continue
            if oc.get(topic, 0) >= max(2, n // 2):
                continue
            ids = [x for x in rmap.get(topic, []) if x][:6]
            if not ids:
                continue
            out.append({
                "gap_type": "changing", "topic": topic, "dimension": "interest_long",
                "key": "change:" + topic,
                "description": "近两周「%s」出现 %d 次，此前较少；可能是兴趣变化，也可能只是阶段性任务"
                               % (topic, n),
                "evidence_ids": ids, "evidence_memory_ids": ids,
                "evidence_summary": "近期相关记录 %d 条" % n,
                "confidence": 0.5, "priority": "P1",
            })
        return out

    def _unfinished(self, now):
        items = self._memories(since=(now - timedelta(days=120)).isoformat(), limit=800)
        out = []
        for r in items:
            if r.get("memory_type") != "task":
                continue
            updated = _parse_dt(r.get("updated_at") or r.get("created_at")) or now
            if (now - updated).days < 10:
                continue
            st = r.get("structured") if isinstance(r.get("structured"), dict) else {}
            if st.get("done") or st.get("status") in ("done", "completed", "cancelled"):
                continue
            mid = r.get("memory_id")
            if not mid:
                continue
            content = str(r.get("content") or "")[:60]
            out.append({
                "gap_type": "unfinished", "topic": "task:" + content[:12],
                "dimension": "project", "key": "task:" + str(mid),
                "description": "任务「%s」超过 10 天没有更新" % content,
                "evidence_ids": [mid], "evidence_memory_ids": [mid],
                "evidence_summary": content, "confidence": 0.6, "priority": "P1",
            })
        for e in self._profile():
            if e.get("dimension") != "goal_long":
                continue
            updated = _parse_dt(e.get("updated_at")) or now
            if (now - updated).days < 30:
                continue
            mids = [str(x) for x in (e.get("memory_ids") or [])]
            out.append({
                "gap_type": "unfinished", "topic": "goal_long",
                "dimension": "goal_long", "key": "goal:" + str(e.get("key") or ""),
                "description": "长期目标 30 天以上没有更新，需要跟进当前进度",
                "evidence_ids": mids + [e.get("entry_id")],
                "evidence_memory_ids": mids,
                "evidence_summary": str(e.get("value"))[:120],
                "confidence": 0.65, "priority": "P1",
            })
        return out

    def _unexplored(self, now):
        """反复出现、但画像里完全没有对应条目的主题。"""
        items = self._memories(since=(now - timedelta(days=30)).isoformat(), limit=600)
        prof = self._profile()
        hay = " ".join(str(e.get("key") or "") + " " + str(e.get("value") or "")
                       for e in prof).lower()
        counts, ids = {}, {}
        for r in items:
            for ent in _entities(r):
                if len(ent) < 2:
                    continue
                counts[ent] = counts.get(ent, 0) + 1
                ids.setdefault(ent, []).append(r.get("memory_id"))
        out = []
        for topic, n in sorted(counts.items(), key=lambda kv: -kv[1]):
            if n < 4 or topic.lower() in hay:
                continue
            ev = [x for x in ids.get(topic, []) if x][:6]
            out.append({
                "gap_type": "unexplored", "topic": topic, "dimension": "interest_short",
                "key": "unexplored:" + topic,
                "description": "用户反复提到「%s」，但画像里还没有对应条目" % topic,
                "evidence_ids": ev, "evidence_memory_ids": ev,
                "evidence_summary": "近 30 天出现 %d 次" % n,
                "confidence": 0.55, "priority": "P2",
            })
            if len(out) >= 3:
                break
        return out
