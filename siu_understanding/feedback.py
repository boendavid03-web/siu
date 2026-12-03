# -*- coding: utf-8 -*-
"""主动提问的用户反馈与个性化排序倾向。

只做可解释的计数与小幅权重，不训练模型，也不把统计倾向当作人格事实。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta

VERDICTS = ("helpful", "unnecessary", "too_frequent", "already_answered",
            "misunderstood", "mute_topic")

_NEGATIVE = {"unnecessary", "too_frequent", "misunderstood"}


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


class FeedbackStore:
    def __init__(self, db_path, user_id):
        if not user_id or not str(user_id).strip():
            raise ValueError("user_id 必填，不能为空")
        self.db_path = str(db_path)
        self.user_id = str(user_id)
        self._lock = threading.RLock()
        self._conn = None
        self.learning_enabled = True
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
                CREATE TABLE IF NOT EXISTS understanding_feedback (
                    feedback_id TEXT PRIMARY KEY,
                    user_id     TEXT NOT NULL,
                    qid         TEXT,
                    topic       TEXT NOT NULL,
                    gap_type    TEXT,
                    verdict     TEXT NOT NULL,
                    note        TEXT,
                    created_at  TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS uq_feedback_qid_verdict
                    ON understanding_feedback(user_id, qid, verdict)
                    WHERE qid IS NOT NULL;
                CREATE INDEX IF NOT EXISTS idx_feedback_topic
                    ON understanding_feedback(user_id, topic);
                """
            )
            conn.commit()

    def add(self, qid, topic, verdict, gap_type=None, note=None):
        verdict = str(verdict or "").strip()
        if verdict not in VERDICTS:
            raise ValueError("未知反馈: %r" % verdict)
        topic = str(topic or "").strip()[:60]
        if not topic:
            raise ValueError("topic 不能为空")
        qid = str(qid or "").strip() or None
        with self._lock:
            conn = self._connect()
            if qid:
                row = conn.execute(
                    "SELECT feedback_id FROM understanding_feedback"
                    " WHERE user_id = ? AND qid = ? AND verdict = ?",
                    (self.user_id, qid, verdict)).fetchone()
                if row is not None:
                    return {"feedback_id": row["feedback_id"], "duplicate": True}
            fid = _uid("f")
            conn.execute(
                "INSERT INTO understanding_feedback"
                " (feedback_id, user_id, qid, topic, gap_type, verdict, note, created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (fid, self.user_id, qid, topic, gap_type, verdict,
                 str(note or "")[:200], _now_iso()))
            conn.commit()
        return {"feedback_id": fid, "duplicate": False}

    def list(self, limit=200):
        with self._lock:
            rows = self._connect().execute(
                "SELECT * FROM understanding_feedback WHERE user_id = ?"
                " ORDER BY created_at DESC LIMIT ?",
                (self.user_id, int(limit))).fetchall()
        return [dict(r) for r in rows]

    def stats(self):
        rows = self.list(limit=1000)
        out = {}
        for r in rows:
            t = r["topic"]
            d = out.setdefault(t, {"topic": t, "total": 0, "helpful": 0,
                                   "negative": 0, "skipped_verdicts": {},
                                   "last_at": None})
            d["total"] += 1
            if r["verdict"] == "helpful":
                d["helpful"] += 1
            if r["verdict"] in _NEGATIVE:
                d["negative"] += 1
            if not d["last_at"] or r["created_at"] > d["last_at"]:
                d["last_at"] = r["created_at"]
        return out

    # -- 供 ProactiveEngine 调用的两个接口 --------------------------------
    def bias(self, topic, learning=True):
        """返回 [-0.2, 0.08] 的可解释分数修正；学习关闭时恒为 0。"""
        if not learning:
            return 0.0
        s = self.stats().get(str(topic))
        if not s:
            return 0.0
        val = 0.03 * min(s["helpful"], 3) - 0.05 * min(s["negative"], 4)
        return round(max(-0.2, min(0.08, val)), 4)

    def cooling(self, topic, now=None, learning=True):
        """该主题是否处于反馈冷却期；返回 (cooling: bool, until: str|None)。"""
        if not learning:
            return False, None
        now = now or datetime.now()
        if now.tzinfo is not None:
            now = now.replace(tzinfo=None)
        rows = [r for r in self.list(limit=500) if r["topic"] == str(topic)]
        until = None
        neg = [r for r in rows if r["verdict"] in _NEGATIVE]
        freq = [r for r in rows if r["verdict"] == "too_frequent"]
        if freq:
            last = _parse_dt(freq[0]["created_at"])
            if last:
                until = last + timedelta(days=7)
        if len([r for r in neg if r["verdict"] == "unnecessary"]) >= 2:
            last = _parse_dt(neg[0]["created_at"])
            if last:
                cand = last + timedelta(days=14)
                until = max(until, cand) if until else cand
        if until and until >= now:
            return True, until.replace(microsecond=0).isoformat()
        return False, None

    def export_state(self):
        return {"feedback": self.list(limit=5000)}

    def import_state(self, data, *, dry_run=False):
        n = 0
        with self._lock:
            conn = self._connect()
            for f in (data or {}).get("feedback") or []:
                if not isinstance(f, dict) or f.get("verdict") not in VERDICTS:
                    continue
                if conn.execute(
                        "SELECT 1 FROM understanding_feedback WHERE feedback_id = ?",
                        (f.get("feedback_id"),)).fetchone():
                    continue
                n += 1
                if not dry_run:
                    conn.execute(
                        "INSERT INTO understanding_feedback (feedback_id, user_id, qid,"
                        " topic, gap_type, verdict, note, created_at)"
                        " VALUES (?,?,?,?,?,?,?,?)",
                        (f.get("feedback_id") or _uid("f"), self.user_id, f.get("qid"),
                         f.get("topic") or "general", f.get("gap_type"),
                         f["verdict"], f.get("note"), f.get("created_at") or _now_iso()))
            if not dry_run:
                conn.commit()
        return {"feedback": n}
