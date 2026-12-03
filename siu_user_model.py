# -*- coding: utf-8 -*-
"""SIU 2.0 动态用户模型（认知层）。

严格按 ``docs/SIU_API_CONTRACT_2.md`` 第 2 节实现：

- 仅使用标准库（sqlite3 / json / uuid / datetime / re / threading）。
- 所有读写强制按 ``user_id`` 隔离，SQL 必带 ``user_id`` 条件。
- 条目区分 ``inferred``（推断，未确认不得当事实）与 ``confirmed``（用户确认）。
- 变更全部落 ``profile_history``，correct / upsert 后旧值仍留在历史里。

公开方法签名（契约固定，勿改）::

    um = UserModelStore(db_path, user_id)
    um.upsert(dimension, key, value, *, source="inferred|user|memory",
              memory_ids=None, confidence=0.6, confirmed=False,
              valid_from=None, expires_at=None) -> dict
    um.list(dimension=None, *, include_deleted=False) -> dict
    um.confirm(entry_id) / um.correct(entry_id, value) / um.delete(entry_id, reason=None)
    um.snapshot() -> dict
    um.history(entry_id=None, *, since=None) -> list[dict]
    um.gaps() -> list[dict]
    um.stale(days=90, now=None) -> list[dict]
    um.timeline(days=30, now=None) -> list[dict]
    um.answers_to_history_questions(now=None) -> dict
"""

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta

# ---------------------------------------------------------------------------
# 维度与常量
# ---------------------------------------------------------------------------

#: 契约 §2 固定维度清单
DIMENSIONS = [
    "basic", "role", "interest_long", "interest_short", "project",
    "goal_long", "goal_short", "skill", "habit", "interaction_pref",
    "idea", "experience",
]

VALID_SOURCES = {"inferred", "user", "memory"}

#: 每个维度的缺口引导问题与优先级（P0 最优先）
_GAP_META = {
    "basic":            ("怎么称呼你？", "P0"),
    "role":             ("你目前的身份 / 角色是什么（学生、岗位等）？", "P0"),
    "interest_long":    ("你长期关注的研究方向或领域有哪些？", "P1"),
    "interest_short":   ("你最近一段时间在关注什么具体话题？", "P1"),
    "project":          ("你眼下正在推进的项目有哪些？", "P1"),
    "goal_long":        ("你长期想达成的目标是什么？", "P0"),
    "goal_short":       ("你近期的短期目标是什么？", "P1"),
    "skill":            ("你已经掌握或正在练习的技能有哪些？", "P2"),
    "habit":            ("你日常有哪些固定习惯或节奏？", "P2"),
    "interaction_pref": ("你希望我用什么方式和你交流？", "P2"),
    "idea":             ("你最近冒出来过哪些值得记下来的想法？", "P2"),
    "experience":       ("你过去有哪些值得参考的经历？", "P2"),
}

#: 6 个历史回顾问题的元数据（answers_to_history_questions 固定输出）
_HISTORY_QUESTIONS = [
    ("recent_focus",        "最近一个月在关注什么？"),
    ("interest_change",     "研究兴趣有什么变化？"),
    ("unfinished_goals",   "有哪些长期目标一直没有完成？"),
    ("valuable_ideas",      "过去有哪些值得保留的想法？"),
    ("recent_life_focus",   "最近学习和生活的重心是什么？"),
    ("abandoned_plans",     "有哪些计划你已经主动放弃了？"),
]


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------

def _uid(prefix):
    return prefix + "_" + uuid.uuid4().hex


def _now_iso(now=None):
    dt = now if isinstance(now, datetime) else datetime.now()
    return dt.replace(microsecond=0).isoformat()


def _parse_dt(s):
    """把 ISO 字符串解析成 naive datetime；无法解析时返回 None。"""
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s))
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)
        return dt
    except ValueError:
        return None


def _clamp_confidence(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        v = 0.6
    return min(1.0, max(0.0, v))


class UserModelStore:
    """用户画像存储；按 ``user_id`` 强制隔离。"""

    def __init__(self, db_path, user_id):
        if not user_id or not str(user_id).strip():
            raise ValueError("user_id 必填，不能为空")
        self.db_path = str(db_path)
        self.user_id = str(user_id)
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
                CREATE TABLE IF NOT EXISTS profile_entries (
                    entry_id     TEXT PRIMARY KEY,
                    user_id      TEXT NOT NULL,
                    dimension    TEXT NOT NULL,
                    key          TEXT NOT NULL,
                    value        TEXT NOT NULL,
                    source       TEXT NOT NULL,
                    memory_ids   TEXT NOT NULL DEFAULT '[]',
                    confidence   REAL NOT NULL DEFAULT 0.6,
                    confirmed    INTEGER NOT NULL DEFAULT 0,
                    valid_from   TEXT,
                    expires_at   TEXT,
                    status       TEXT NOT NULL DEFAULT 'active',
                    created_at   TEXT NOT NULL,
                    updated_at   TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_profile_user
                    ON profile_entries(user_id, status);
                CREATE UNIQUE INDEX IF NOT EXISTS uq_profile_user_dim_key
                    ON profile_entries(user_id, dimension, key)
                    WHERE status = 'active';

                CREATE TABLE IF NOT EXISTS profile_history (
                    hist_id        TEXT PRIMARY KEY,
                    user_id        TEXT NOT NULL,
                    entry_id       TEXT NOT NULL,
                    action         TEXT NOT NULL,
                    old_value      TEXT,
                    old_confidence REAL,
                    old_confirmed  INTEGER,
                    old_source     TEXT,
                    snapshot       TEXT,
                    reason         TEXT,
                    created_at     TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_hist_entry
                    ON profile_history(user_id, entry_id);
                CREATE INDEX IF NOT EXISTS idx_hist_time
                    ON profile_history(user_id, created_at);

                -- 2.1：用户否认过的画像 tombstone。投影/推断必须先查这里，
                -- 否则同一 (dimension, key) 会换一个 entry_id 复活。
                CREATE TABLE IF NOT EXISTS profile_denials (
                    denial_id   TEXT PRIMARY KEY,
                    user_id     TEXT NOT NULL,
                    entry_id    TEXT,
                    dimension   TEXT NOT NULL,
                    key         TEXT NOT NULL,
                    memory_ids  TEXT NOT NULL DEFAULT '[]',
                    reason      TEXT,
                    status      TEXT NOT NULL DEFAULT 'active',
                    created_at  TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS uq_denial_user_dim_key
                    ON profile_denials(user_id, dimension, key)
                    WHERE status = 'active';

                -- 2.1：按维度关闭自动推断。与"删除个人信息"是两件事。
                CREATE TABLE IF NOT EXISTS profile_suppressions (
                    user_id     TEXT NOT NULL,
                    dimension   TEXT NOT NULL,
                    enabled     INTEGER NOT NULL DEFAULT 1,
                    reason      TEXT,
                    updated_at  TEXT NOT NULL,
                    PRIMARY KEY (user_id, dimension)
                );
                """
            )
            conn.commit()

    # ------------------------------------------------------------------
    # 序列化
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_entry(row):
        if row is None:
            return None
        d = dict(row)
        try:
            d["memory_ids"] = json.loads(d.get("memory_ids") or "[]")
        except (ValueError, TypeError):
            d["memory_ids"] = []
        d["confirmed"] = bool(d.get("confirmed"))
        d["confidence"] = float(d.get("confidence") or 0.0)
        return d

    def _append_history(self, conn, entry, action, reason=None):
        old = self._row_to_entry(entry)
        conn.execute(
            """
            INSERT INTO profile_history
                (hist_id, user_id, entry_id, action, old_value, old_confidence,
                 old_confirmed, old_source, snapshot, reason, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _uid("h"), self.user_id, entry["entry_id"], action,
                entry["value"], entry["confidence"], entry["confirmed"],
                entry["source"], json.dumps(old, ensure_ascii=False), reason,
                _now_iso(),
            ),
        )

    def _load_active(self, conn, entry_id):
        row = conn.execute(
            """
            SELECT * FROM profile_entries
            WHERE entry_id = ? AND user_id = ? AND status = 'active'
            """,
            (entry_id, self.user_id),
        ).fetchone()
        return self._row_to_entry(row)

    # ------------------------------------------------------------------
    # 写入 API
    # ------------------------------------------------------------------

    def upsert(self, dimension, key, value, *, source="inferred", memory_ids=None,
               confidence=0.6, confirmed=False, valid_from=None, expires_at=None):
        """新增或更新一个维度条目。

        同一 ``(user_id, dimension, key)`` 的活跃条目已存在时，先把旧值写入
        ``profile_history`` 再更新；已确认状态不会被后续推断自动撤销。

        2.1 防护：
        - 被用户否认过的 ``(dimension, key)``，``inferred`` / ``memory`` 来源
          一律不再生成（返回 None），换 entry_id 也不行；
        - 被用户关闭自动推断的维度，``inferred`` / ``memory`` 来源不生成；
        - 只有 ``source='user'``（用户自己说/填的）可以覆盖否认与关闭。
        """
        if dimension not in DIMENSIONS:
            raise ValueError("未知维度: %r（合法值: %s）" % (dimension, ", ".join(DIMENSIONS)))
        if source not in VALID_SOURCES:
            raise ValueError("未知 source: %r（合法值: inferred/user/memory）" % source)
        if key is None or not str(key).strip():
            raise ValueError("key 不能为空")
        key = str(key).strip()
        value = "" if value is None else str(value)
        memory_ids = list(memory_ids or [])

        if source != "user":
            if self.is_denied(dimension, key):
                return None
            if self.is_suppressed(dimension):
                return None
        else:
            # 用户主动填写/纠正：以用户为准，撤销同 key 的否认。
            self.revoke_denial(dimension, key, reason="user_override")

        confidence = _clamp_confidence(confidence)
        confirmed = 1 if confirmed else 0
        now_iso = _now_iso()

        with self._lock:
            conn = self._connect()
            existing = conn.execute(
                """
                SELECT * FROM profile_entries
                WHERE user_id = ? AND dimension = ? AND key = ? AND status = 'active'
                """,
                (self.user_id, dimension, key),
            ).fetchone()

            if existing is not None:
                old = self._row_to_entry(existing)
                # 2.2：未经用户确认的推断不得覆盖已确认事实（换 key / 重建条目也不行）。
                if old["confirmed"] and source != "user" and str(old["value"]) != value:
                    conn.commit()
                    return old
                self._append_history(conn, old, "upsert")
                # 已确认过的条目不被新推断自动降级为未确认
                keep_confirmed = old["confirmed"] or confirmed
                conn.execute(
                    """
                    UPDATE profile_entries
                       SET value = ?, source = ?, memory_ids = ?, confidence = ?,
                           confirmed = ?, valid_from = COALESCE(?, valid_from),
                           expires_at = ?, updated_at = ?
                     WHERE entry_id = ? AND user_id = ?
                    """,
                    (
                        value, source, json.dumps(memory_ids, ensure_ascii=False),
                        confidence, keep_confirmed, valid_from, expires_at, now_iso,
                        old["entry_id"], self.user_id,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM profile_entries WHERE entry_id = ?",
                    (old["entry_id"],),
                ).fetchone()
                entry = self._row_to_entry(row)
            else:
                entry_id = _uid("p")
                conn.execute(
                    """
                    INSERT INTO profile_entries
                        (entry_id, user_id, dimension, key, value, source, memory_ids,
                         confidence, confirmed, valid_from, expires_at, status,
                         created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                    """,
                    (
                        entry_id, self.user_id, dimension, key, value, source,
                        json.dumps(memory_ids, ensure_ascii=False), confidence,
                        confirmed, valid_from or now_iso, expires_at, now_iso, now_iso,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM profile_entries WHERE entry_id = ?", (entry_id,)
                ).fetchone()
                entry = self._row_to_entry(row)
            conn.commit()
            return entry

    def confirm(self, entry_id):
        """把条目标记为用户已确认。"""
        with self._lock:
            conn = self._connect()
            entry = self._load_active(conn, entry_id)
            if entry is None:
                raise KeyError("条目不存在或不属于当前用户: %s" % entry_id)
            if not entry["confirmed"]:
                self._append_history(conn, entry, "confirm")
                conn.execute(
                    "UPDATE profile_entries SET confirmed = 1, updated_at = ? "
                    "WHERE entry_id = ? AND user_id = ?",
                    (_now_iso(), entry_id, self.user_id),
                )
                conn.commit()
            return self._load_active(conn, entry_id)

    def correct(self, entry_id, value):
        """用户纠正条目内容：新值记为用户本人确认（source=user, confirmed=True），
        旧值完整留在 history。"""
        value = "" if value is None else str(value)
        with self._lock:
            conn = self._connect()
            entry = self._load_active(conn, entry_id)
            if entry is None:
                raise KeyError("条目不存在或不属于当前用户: %s" % entry_id)
            self._append_history(conn, entry, "correct")
            conn.execute(
                """
                UPDATE profile_entries
                   SET value = ?, source = 'user', confirmed = 1, confidence = 1.0,
                       updated_at = ?
                 WHERE entry_id = ? AND user_id = ?
                """,
                (value, _now_iso(), entry_id, self.user_id),
            )
            conn.commit()
            return self._load_active(conn, entry_id)

    def delete(self, entry_id, reason=None):
        """软删除；旧值仍可在 history 与 include_deleted 列表中追溯。"""
        with self._lock:
            conn = self._connect()
            entry = self._load_active(conn, entry_id)
            if entry is None:
                return False
            self._append_history(conn, entry, "delete", reason=reason)
            conn.execute(
                "UPDATE profile_entries SET status = 'deleted', updated_at = ? "
                "WHERE entry_id = ? AND user_id = ?",
                (_now_iso(), entry_id, self.user_id),
            )
            conn.commit()
            return True

    # ------------------------------------------------------------------
    # 2.1 否认 / 禁止推断
    # ------------------------------------------------------------------

    def deny(self, entry_id, reason=None):
        """用户否认一条画像：写 tombstone 并把条目状态改为 ``denied``。

        tombstone 以 ``(user_id, dimension, canonical key)`` 唯一，投影与
        ``upsert(source=inferred|memory)`` 都必须尊重它，因此换 entry_id、
        清缓存、换设备都不会复活。
        """
        with self._lock:
            conn = self._connect()
            entry = self._load_active(conn, entry_id)
            if entry is None:
                return None
            self._append_history(conn, entry, "deny", reason=reason)
            conn.execute(
                "UPDATE profile_entries SET status = 'denied', updated_at = ? "
                "WHERE entry_id = ? AND user_id = ?",
                (_now_iso(), entry_id, self.user_id),
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO profile_denials
                    (denial_id, user_id, entry_id, dimension, key, memory_ids,
                     reason, status, created_at)
                VALUES (
                    COALESCE((SELECT denial_id FROM profile_denials
                               WHERE user_id = ? AND dimension = ? AND key = ?
                                 AND status = 'active'), ?),
                    ?, ?, ?, ?, ?, ?, 'active', ?)
                """,
                (
                    self.user_id, entry["dimension"], entry["key"], _uid("d"),
                    self.user_id, entry_id, entry["dimension"], entry["key"],
                    json.dumps(entry.get("memory_ids") or [], ensure_ascii=False),
                    reason, _now_iso(),
                ),
            )
            conn.commit()
            return {
                "entry_id": entry_id,
                "dimension": entry["dimension"],
                "key": entry["key"],
                "denied_at": _now_iso(),
            }

    def revoke_denial(self, dimension, key, reason=None):
        """撤销某条否认（仅用户主动覆盖时调用，不对外暴露）。"""
        with self._lock:
            conn = self._connect()
            cur = conn.execute(
                "UPDATE profile_denials SET status = 'revoked' "
                "WHERE user_id = ? AND dimension = ? AND key = ? AND status = 'active'",
                (self.user_id, dimension, str(key).strip()),
            )
            conn.commit()
            return cur.rowcount > 0

    def is_denied(self, dimension, key):
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT 1 FROM profile_denials WHERE user_id = ? AND dimension = ?"
                " AND key = ? AND status = 'active' LIMIT 1",
                (self.user_id, dimension, str(key).strip()),
            ).fetchone()
        return row is not None

    def denied(self):
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT * FROM profile_denials WHERE user_id = ? AND status = 'active'"
                " ORDER BY created_at DESC",
                (self.user_id,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["memory_ids"] = json.loads(d.get("memory_ids") or "[]")
            except (ValueError, TypeError):
                d["memory_ids"] = []
            out.append(d)
        return out

    def suppress(self, dimension, enabled=True, reason=None):
        """开启/关闭某个维度的自动推断。开启时把该维度已有的非用户条目退出活跃。"""
        if dimension not in DIMENSIONS:
            raise ValueError("未知维度: %r" % dimension)
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                INSERT INTO profile_suppressions (user_id, dimension, enabled, reason, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id, dimension) DO UPDATE SET
                    enabled = excluded.enabled,
                    reason = excluded.reason,
                    updated_at = excluded.updated_at
                """,
                (self.user_id, dimension, 1 if enabled else 0, reason, _now_iso()),
            )
            if enabled:
                # 自动推断出来的条目不再进入模型；用户自己填的保留。
                conn.execute(
                    "UPDATE profile_entries SET status = 'suppressed', updated_at = ?"
                    " WHERE user_id = ? AND dimension = ? AND status = 'active'"
                    " AND source IN ('inferred', 'memory')",
                    (_now_iso(), self.user_id, dimension),
                )
            conn.commit()
        return {"dimension": dimension, "enabled": bool(enabled), "reason": reason}

    def is_suppressed(self, dimension):
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT enabled FROM profile_suppressions WHERE user_id = ? AND dimension = ?",
                (self.user_id, dimension),
            ).fetchone()
        return bool(row and row["enabled"])

    def suppressions(self):
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT dimension, enabled, reason, updated_at FROM profile_suppressions"
                " WHERE user_id = ? AND enabled = 1 ORDER BY dimension",
                (self.user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def suppressed_dimensions(self):
        return [r["dimension"] for r in self.suppressions()]

    def export_state(self):
        """导出画像相关状态（含否认 tombstone 与抑制维度），供整机备份。"""
        with self._lock:
            conn = self._connect()
            entries = [dict(r) for r in conn.execute(
                "SELECT * FROM profile_entries WHERE user_id = ?", (self.user_id,)).fetchall()]
            denials = [dict(r) for r in conn.execute(
                "SELECT * FROM profile_denials WHERE user_id = ?", (self.user_id,)).fetchall()]
            sups = [dict(r) for r in conn.execute(
                "SELECT * FROM profile_suppressions WHERE user_id = ?", (self.user_id,)).fetchall()]
        return {"entries": entries, "denials": denials, "suppressions": sups}

    def import_state(self, data, *, dry_run=False):
        """恢复画像状态；已存在的 entry/denial 不覆盖（幂等，可重复执行）。"""
        data = data or {}
        denials = list(data.get("denials") or [])
        sups = list(data.get("suppressions") or [])
        counts = {"denials": 0, "suppressions": 0}
        with self._lock:
            conn = self._connect()
            for d in denials:
                if not isinstance(d, dict) or not d.get("dimension") or not d.get("key"):
                    continue
                exists = conn.execute(
                    "SELECT 1 FROM profile_denials WHERE user_id = ? AND dimension = ?"
                    " AND key = ? AND status = 'active'",
                    (self.user_id, d["dimension"], d["key"])).fetchone()
                if exists:
                    continue
                counts["denials"] += 1
                if not dry_run:
                    conn.execute(
                        "INSERT INTO profile_denials (denial_id, user_id, entry_id, dimension,"
                        " key, memory_ids, reason, status, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                        (_uid("d"), self.user_id, d.get("entry_id"), d["dimension"], d["key"],
                         json.dumps(d.get("memory_ids") or [], ensure_ascii=False),
                         d.get("reason"), "active", d.get("created_at") or _now_iso()))
            for s in sups:
                if not isinstance(s, dict) or not s.get("dimension"):
                    continue
                if not s.get("enabled"):
                    continue
                exists = conn.execute(
                    "SELECT 1 FROM profile_suppressions WHERE user_id = ? AND dimension = ?"
                    " AND enabled = 1", (self.user_id, s["dimension"])).fetchone()
                if exists:
                    continue
                counts["suppressions"] += 1
                if not dry_run:
                    conn.execute(
                        "INSERT INTO profile_suppressions (user_id, dimension, enabled, reason,"
                        " updated_at) VALUES (?,?,1,?,?) ON CONFLICT(user_id, dimension)"
                        " DO UPDATE SET enabled = 1, reason = excluded.reason",
                        (self.user_id, s["dimension"], s.get("reason") or "import", _now_iso()))
            if not dry_run:
                conn.commit()
        return counts

    # ------------------------------------------------------------------
    # 读取 API
    # ------------------------------------------------------------------

    def list(self, dimension=None, *, include_deleted=False):
        sql = "SELECT * FROM profile_entries WHERE user_id = ?"
        params = [self.user_id]
        if not include_deleted:
            sql += " AND status = 'active'"
        if dimension is not None:
            sql += " AND dimension = ?"
            params.append(dimension)
        sql += " ORDER BY dimension ASC, updated_at DESC"
        with self._lock:
            conn = self._connect()
            rows = conn.execute(sql, params).fetchall()
        return {"items": [self._row_to_entry(r) for r in rows]}

    def snapshot(self):
        """当前画像快照。

        - ``dimensions``：所有活跃条目（含未确认推断）分组视图；
        - ``confirmed_dimensions``：仅用户已确认条目的视图（未确认推断不进入）。
        """
        items = self.list()["items"]
        dimensions, confirmed_dimensions = {}, {}
        updated_at = None
        for e in items:
            dimensions.setdefault(e["dimension"], []).append(e)
            if e["confirmed"]:
                confirmed_dimensions.setdefault(e["dimension"], []).append(e)
            if updated_at is None or (e["updated_at"] or "") > updated_at:
                updated_at = e["updated_at"]
        return {
            "dimensions": dimensions,
            "confirmed_dimensions": confirmed_dimensions,
            "updated_at": updated_at,
            # 2.1：真实的持久化否认/抑制状态，前端四态直接读这里。
            "denied": [e for e in self.list(include_deleted=True)["items"]
                       if e["status"] == "denied"],
            "denials": self.denied(),
            "suppressed": self.suppressions(),
        }

    def history(self, entry_id=None, *, since=None):
        sql = "SELECT * FROM profile_history WHERE user_id = ?"
        params = [self.user_id]
        if entry_id is not None:
            sql += " AND entry_id = ?"
            params.append(entry_id)
        if since is not None:
            sql += " AND created_at >= ?"
            params.append(since)
        sql += " ORDER BY created_at ASC, hist_id ASC"
        with self._lock:
            conn = self._connect()
            rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["snapshot"] = json.loads(d.get("snapshot") or "null")
            except (ValueError, TypeError):
                d["snapshot"] = None
            out.append(d)
        return out

    def gaps(self):
        """缺失维度清单 -> [{"dimension", "key", "question", "priority"}]。"""
        existing = {e["dimension"] for e in self.list()["items"]}
        gaps = []
        for dim in DIMENSIONS:
            if dim in existing:
                continue
            question, priority = _GAP_META[dim]
            gaps.append({
                "dimension": dim,
                "key": "missing:" + dim,
                "question": question,
                "priority": priority,
            })
        return gaps

    def stale(self, days=90, now=None):
        """超过 ``days`` 天未更新，或已过 ``expires_at`` 的活跃条目。"""
        now = now or datetime.now()
        if now.tzinfo is not None:
            now = now.replace(tzinfo=None)
        cutoff = now - timedelta(days=days)
        out = []
        for e in self.list()["items"]:
            updated = _parse_dt(e["updated_at"])
            expired = _parse_dt(e["expires_at"])
            reasons = []
            if updated is not None and updated < cutoff:
                reasons.append("outdated")
            if expired is not None and expired <= now:
                reasons.append("expired")
            if reasons:
                e = dict(e)
                e["stale_reasons"] = reasons
                out.append(e)
        out.sort(key=lambda x: x["updated_at"] or "")
        return out

    def timeline(self, days=30, now=None):
        """最近 ``days`` 天内有更新的活跃条目（按更新时间倒序）。"""
        now = now or datetime.now()
        if now.tzinfo is not None:
            now = now.replace(tzinfo=None)
        cutoff = now - timedelta(days=days)
        out = []
        for e in self.list()["items"]:
            updated = _parse_dt(e["updated_at"])
            if updated is not None and updated >= cutoff:
                item = dict(e)
                item["days_ago"] = round((now - updated).total_seconds() / 86400.0, 2)
                out.append(item)
        out.sort(key=lambda x: x["updated_at"] or "", reverse=True)
        return out

    # ------------------------------------------------------------------
    # 历史回顾 6 问
    # ------------------------------------------------------------------

    @staticmethod
    def _compact(entry):
        return {
            "entry_id": entry["entry_id"],
            "dimension": entry["dimension"],
            "key": entry["key"],
            "value": entry["value"],
            "updated_at": entry["updated_at"],
            "confidence": entry["confidence"],
            "confirmed": entry["confirmed"],
        }

    def answers_to_history_questions(self, now=None):
        """固定 6 问的答案。

        答案只能来自已存储条目；数据不足时 ``insufficient_data=True``、
        ``items=[]``、``summary=""``，不编造内容。
        """
        now = now or datetime.now()
        if now.tzinfo is not None:
            now = now.replace(tzinfo=None)
        month_ago = now - timedelta(days=30)
        fortnight_ago = now - timedelta(days=14)
        long_ago = now - timedelta(days=30)

        active = self.list()["items"]
        all_rows = self.list(include_deleted=True)["items"]
        history = self.history()

        by_dim = {}
        for e in active:
            by_dim.setdefault(e["dimension"], []).append(e)

        def pick(dims, since=None):
            rows = []
            for d in dims:
                for e in by_dim.get(d, []):
                    updated = _parse_dt(e["updated_at"])
                    if since is None or (updated is not None and updated >= since):
                        rows.append(e)
            return [self._compact(e) for e in rows]

        # Q1 最近一个月关注什么：短期兴趣 / 项目 / 想法 / 技能，近 30 天更新
        q1 = pick(["interest_short", "project", "idea", "skill"], month_ago)

        # Q2 研究兴趣变化：兴趣维度上发生过 upsert / correct 的历史记录
        interest_entry_ids = {
            e["entry_id"] for e in active
            if e["dimension"] in ("interest_long", "interest_short")
        }
        change_items = []
        for h in history:
            if h["entry_id"] in interest_entry_ids and h["action"] in ("upsert", "correct"):
                snap = h.get("snapshot") or {}
                change_items.append({
                    "history_id": h["hist_id"],
                    "entry_id": h["entry_id"],
                    "dimension": snap.get("dimension"),
                    "old_value": h.get("old_value"),
                    "action": h["action"],
                    "created_at": h["created_at"],
                })
        q2 = change_items

        # Q3 长期未完成目标：目标类条目超过 30 天未更新（视为长期搁置）
        q3 = []
        for e in by_dim.get("goal_long", []) + by_dim.get("goal_short", []):
            updated = _parse_dt(e["updated_at"])
            if updated is not None and updated < long_ago:
                q3.append(self._compact(e))

        # Q4 过去有价值的想法：idea 维度、置信度 >= 0.6
        q4 = [self._compact(e) for e in by_dim.get("idea", []) if e["confidence"] >= 0.6]

        # Q5 最近学习生活重心：项目 / 技能 / 习惯 / 经历，近 14 天更新
        q5 = pick(["project", "skill", "habit", "experience"], fortnight_ago)

        # Q6 已主动放弃的计划：被软删除的目标 / 项目 / 想法条目
        q6 = []
        for e in all_rows:
            if e["status"] == "deleted" and e["dimension"] in (
                "goal_long", "goal_short", "project", "idea"
            ):
                q6.append(self._compact(e))

        payloads = [q1, q2, q3, q4, q5, q6]
        answers = {}
        for (qid, question), items in zip(_HISTORY_QUESTIONS, payloads):
            insufficient = len(items) == 0
            summary = ""
            if not insufficient:
                if qid == "interest_change":
                    summary = "；".join(
                        "%s：%s → %s" % (
                            i["dimension"], i["old_value"],
                            next((a["value"] for a in active
                                  if a["entry_id"] == i["entry_id"]), ""),
                        )
                        for i in items[:5]
                    )
                else:
                    summary = "；".join(str(i.get("value", "")) for i in items[:5])
            answers[qid] = {
                "id": qid,
                "question": question,
                "insufficient_data": insufficient,
                "items": items,
                "summary": summary,
            }
        return answers
