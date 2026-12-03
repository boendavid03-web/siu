"""SIU 2.0 本地长期记忆引擎。

仅依赖 Python 标准库：sqlite3 / json / uuid / datetime / re / threading。
存储后端为 SQLite + FTS5，所有公开查询强制带 ``user_id`` 条件做账号隔离。

设计要点（对应 docs/SIU_API_CONTRACT_2.md 第 1 节）：
- ``memories`` 主表 + ``memory_history`` 快照表 + ``memories_fts`` FTS5 外部内容表；
- 中文检索：unicode61 分词对 CJK 整段成词，因此写入时把中文按 2-gram 展开到
  ``content_ngram`` 列一并建索引，查询词走同样的 2-gram 处理；
- 相似度自实现：字符级 2-gram Jaccard + 实体重叠，不引入第三方库；
- 每个实例一条连接，WAL + ``check_same_thread=False`` + 内部 RLock。
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

__all__ = ["MemoryStore", "estimate_tokens", "tokenize", "jaccard"]

VALID_TYPES = {
    "semantic", "episodic", "preference", "goal",
    "task", "reflection", "interaction",
}
VALID_SENSITIVITY = {"normal", "private", "sensitive"}
VALID_STATUS = {"active", "superseded", "deleted"}

_CJK_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
_ASCII_TOKEN_RE = re.compile(r"[a-z0-9]+")
_FTS_SPECIAL_RE = re.compile(r'["^:*()\-]')


# --------------------------------------------------------------------------- #
# 纯函数工具
# --------------------------------------------------------------------------- #

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def tokenize(text: Optional[str]) -> set:
    """分词为集合：CJK 连续段拆 2-gram；ASCII 转小写 alnum 词。"""
    text = (text or "").lower()
    tokens: set = set()
    for part in re.split(r"\s+", text.strip()):
        if not part:
            continue
        cjk = _CJK_RE.findall(part)
        if cjk:
            if len(cjk) == 1:
                tokens.add(cjk[0])
            else:
                for i in range(len(cjk) - 1):
                    tokens.add(cjk[i] + cjk[i + 1])
        for word in _ASCII_TOKEN_RE.findall(part):
            tokens.add(word)
    return tokens


def ngram_expand(text: Optional[str]) -> str:
    """把分词集合拼成空格分隔字符串，写入 FTS 的 ngram 列。"""
    return " ".join(sorted(tokenize(text)))


def estimate_tokens(text: Optional[str]) -> int:
    """token 估算：中文字符数 + 非中文字符数/4（向上取整）。"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if _CJK_RE.match(ch))
    other = len(text) - cjk
    return cjk + math.ceil(other / 4)


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _recency_score(created_at: str, now: Optional[datetime] = None) -> float:
    """新近度 0..1：30 天半衰期式衰减，只降权不删除。"""
    dt = _parse_iso(created_at)
    if dt is None:
        return 0.5
    now = now or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    age_days = max(0.0, (now - dt).total_seconds() / 86400.0)
    return 1.0 / (1.0 + age_days / 30.0)


# --------------------------------------------------------------------------- #
# DDL
# --------------------------------------------------------------------------- #

_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    memory_id          TEXT PRIMARY KEY,
    user_id            TEXT NOT NULL,
    memory_type        TEXT NOT NULL,
    content            TEXT NOT NULL,
    content_ngram      TEXT NOT NULL DEFAULT '',
    structured_data    TEXT NOT NULL DEFAULT '{}',
    source             TEXT NOT NULL DEFAULT 'chat',
    external_id        TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    last_accessed_at  TEXT NOT NULL,
    importance         REAL NOT NULL DEFAULT 0.5,
    confidence         REAL NOT NULL DEFAULT 0.7,
    sensitivity        TEXT NOT NULL DEFAULT 'normal',
    status             TEXT NOT NULL DEFAULT 'active',
    related_entities   TEXT NOT NULL DEFAULT '[]',
    supersedes          TEXT,
    embedding_version  TEXT NOT NULL DEFAULT '',
    access_count       INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_mem_user_status_type
    ON memories(user_id, status, memory_type);

CREATE UNIQUE INDEX IF NOT EXISTS uq_mem_user_source_ext
    ON memories(user_id, source, external_id)
    WHERE external_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS memory_history (
    history_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id    TEXT NOT NULL,
    user_id      TEXT NOT NULL,
    action       TEXT NOT NULL,
    snapshot     TEXT NOT NULL,
    changed_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_hist_memory ON memory_history(memory_id);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    content,
    content_ngram,
    related_entities,
    content='memories',
    content_rowid='rowid',
    tokenize='unicode61'
);

CREATE TRIGGER IF NOT EXISTS trg_mem_fts_insert AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, content, content_ngram, related_entities)
    VALUES (new.rowid, new.content, new.content_ngram, new.related_entities);
END;

CREATE TRIGGER IF NOT EXISTS trg_mem_fts_delete AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, content_ngram, related_entities)
    VALUES ('delete', old.rowid, old.content, old.content_ngram, old.related_entities);
END;

CREATE TRIGGER IF NOT EXISTS trg_mem_fts_update AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, content_ngram, related_entities)
    VALUES ('delete', old.rowid, old.content, old.content_ngram, old.related_entities);
    INSERT INTO memories_fts(rowid, content, content_ngram, related_entities)
    VALUES (new.rowid, new.content, new.content_ngram, new.related_entities);
END;
"""


# --------------------------------------------------------------------------- #
# MemoryStore
# --------------------------------------------------------------------------- #

class MemoryStore:
    """长期记忆存储。一个实例绑定一个 ``user_id``，跨实例共享同一个 db 文件。"""

    def __init__(self, db_path: "os.PathLike | str", user_id: str):
        if not user_id or not isinstance(user_id, str):
            raise ValueError("user_id 必填且必须为 str")
        self.user_id = user_id
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        self._in_txn = False

        if self.db_path != ":memory:":
            parent = os.path.dirname(os.path.abspath(self.db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)

        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # ------------------------- 内部工具 ------------------------- #

    def _commit(self) -> None:
        self._conn.commit()
        self._in_txn = False

    def _rollback(self) -> None:
        self._conn.rollback()
        self._in_txn = False

    def _begin(self) -> None:
        if not self._in_txn:
            self._conn.execute("BEGIN")
            self._in_txn = True

    @staticmethod
    def _validate_type(memory_type: str) -> None:
        if memory_type not in VALID_TYPES:
            raise ValueError(
                "memory_type 必须是 %s 之一，收到 %r" % (sorted(VALID_TYPES), memory_type)
            )

    @staticmethod
    def _validate_content(content: str) -> str:
        content = (content or "").strip()
        if not content:
            raise ValueError("content 不能为空")
        if len(content) > 2000:
            raise ValueError("content 长度不得超过 2000 字")
        return content

    def _row_to_dict(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        try:
            d["structured_data"] = json.loads(d.get("structured_data") or "{}")
        except (ValueError, TypeError):
            d["structured_data"] = {}
        try:
            d["related_entities"] = json.loads(d.get("related_entities") or "[]")
        except (ValueError, TypeError):
            d["related_entities"] = []
        d["tokens_estimate"] = estimate_tokens(d.get("content", ""))
        return d

    def _fetch(self, memory_id: str) -> Optional[sqlite3.Row]:
        cur = self._conn.execute(
            "SELECT * FROM memories WHERE memory_id = ? AND user_id = ?",
            (memory_id, self.user_id),
        )
        return cur.fetchone()

    def _fetch_by_ext(self, source: str, external_id: str) -> Optional[sqlite3.Row]:
        cur = self._conn.execute(
            "SELECT * FROM memories WHERE user_id = ? AND source = ? AND external_id = ?",
            (self.user_id, source, external_id),
        )
        return cur.fetchone()

    def _snapshot(self, row: sqlite3.Row, action: str) -> None:
        """变更前写旧值快照到 memory_history。"""
        snapshot = json.dumps(self._row_to_dict(row), ensure_ascii=False)
        self._conn.execute(
            "INSERT INTO memory_history (memory_id, user_id, action, snapshot, changed_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (row["memory_id"], self.user_id, action, snapshot, _now_iso()),
        )

    def _touch(self, memory_id: str) -> None:
        self._conn.execute(
            "UPDATE memories SET updated_at = ? WHERE memory_id = ? AND user_id = ?",
            (_now_iso(), memory_id, self.user_id),
        )

    def _similarity(self, content: str, entities: List[str], row: sqlite3.Row) -> float:
        jac = jaccard(tokenize(content), tokenize(row["content"]))
        try:
            row_ents = set(json.loads(row["related_entities"] or "[]"))
        except (ValueError, TypeError):
            row_ents = set()
        ent_overlap = 0.0
        if entities or row_ents:
            ent_overlap = jaccard(set(entities or []), row_ents)
        return 0.7 * jac + 0.3 * ent_overlap

    @staticmethod
    def _build_fts_query(query: str) -> str:
        """把查询词转成 FTS5 MATCH 表达式：CJK 拆 bigram，ASCII 取整词，全部加引号。"""
        tokens: List[str] = []
        for part in re.split(r"\s+", (query or "").strip().lower()):
            if not part:
                continue
            cjk = _CJK_RE.findall(part)
            if cjk:
                if len(cjk) == 1:
                    tokens.append(cjk[0])
                else:
                    for i in range(len(cjk) - 1):
                        tokens.append(cjk[i] + cjk[i + 1])
            for word in _ASCII_TOKEN_RE.findall(part):
                tokens.append(word)
        safe = []
        for tok in tokens:
            tok = _FTS_SPECIAL_RE.sub("", tok)
            if tok:
                safe.append('"%s"' % tok)
        return " ".join(safe)

    # ------------------------- 公开 API ------------------------- #

    def add(
        self,
        memory_type: str,
        content: str,
        *,
        structured: Optional[Dict[str, Any]] = None,
        source: str = "chat",
        external_id: Optional[str] = None,
        importance: float = 0.5,
        confidence: float = 0.7,
        sensitivity: str = "normal",
        entities: Optional[List[str]] = None,
        supersedes: Optional[str] = None,
        dedupe: bool = True,
    ) -> Dict[str, Any]:
        self._validate_type(memory_type)
        content = self._validate_content(content)
        if sensitivity not in VALID_SENSITIVITY:
            raise ValueError("sensitivity 必须是 %s 之一" % sorted(VALID_SENSITIVITY))
        entities = list(entities or [])
        structured = dict(structured or {})

        with self._lock:
            if dedupe:
                dup = self._find_duplicate(memory_type, content, entities)
                if dup is not None:
                    self._touch(dup["memory_id"])
                    if not self._in_txn:
                        self._commit()
                    return self.get(dup["memory_id"])

            memory_id = "m_" + uuid.uuid4().hex
            now = _now_iso()
            self._conn.execute(
                """INSERT INTO memories (
                    memory_id, user_id, memory_type, content, content_ngram,
                    structured_data, source, external_id, created_at, updated_at,
                    last_accessed_at, importance, confidence, sensitivity, status,
                    related_entities, supersedes, embedding_version, access_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    memory_id, self.user_id, memory_type, content, ngram_expand(content),
                    json.dumps(structured, ensure_ascii=False), source,
                    (str(external_id) if external_id is not None else None),
                    now, now, now, float(importance), float(confidence), sensitivity,
                    "active", json.dumps(entities, ensure_ascii=False),
                    supersedes, "", 0,
                ),
            )
            if not self._in_txn:
                self._commit()
            row = self.get(memory_id)
            assert row is not None
            return row

    def _find_duplicate(
        self, memory_type: str, content: str, entities: List[str]
    ) -> Optional[Dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM memories WHERE user_id = ? AND memory_type = ? AND status = 'active'",
            (self.user_id, memory_type),
        ).fetchall()
        best: Optional[sqlite3.Row] = None
        # 去重以字符级 2-gram Jaccard 为准，避免实体重叠把纯文本高相似压到阈值以下。
        for row in rows:
            jac = jaccard(tokenize(content), tokenize(row["content"]))
            if jac >= 0.75:
                best = row
                break
        return self._row_to_dict(best) if best is not None else None

    def get(self, memory_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._fetch(memory_id)
            if row is None or row["status"] == "deleted":
                return None
            return self._row_to_dict(row)

    def update(
        self,
        memory_id: str,
        *,
        content: Optional[str] = None,
        importance: Optional[float] = None,
        confidence: Optional[float] = None,
        sensitivity: Optional[str] = None,
        status: Optional[str] = None,
        structured: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._fetch(memory_id)
            if row is None:
                return None
            self._snapshot(row, "update")

            fields: List[str] = []
            values: List[Any] = []
            if content is not None:
                content = self._validate_content(content)
                fields += ["content = ?", "content_ngram = ?"]
                values += [content, ngram_expand(content)]
            if importance is not None:
                fields.append("importance = ?")
                values.append(float(importance))
            if confidence is not None:
                fields.append("confidence = ?")
                values.append(float(confidence))
            if sensitivity is not None:
                if sensitivity not in VALID_SENSITIVITY:
                    raise ValueError("sensitivity 非法")
                fields.append("sensitivity = ?")
                values.append(sensitivity)
            if status is not None:
                if status not in VALID_STATUS:
                    raise ValueError("status 非法")
                fields.append("status = ?")
                values.append(status)
            if structured is not None:
                fields.append("structured_data = ?")
                values.append(json.dumps(dict(structured), ensure_ascii=False))

            fields.append("updated_at = ?")
            values.append(_now_iso())
            values += [memory_id, self.user_id]
            self._conn.execute(
                "UPDATE memories SET %s WHERE memory_id = ? AND user_id = ?"
                % ", ".join(fields),
                values,
            )
            if not self._in_txn:
                self._commit()
            return self.get(memory_id)

    def delete(self, memory_id: str, hard: bool = False) -> bool:
        with self._lock:
            row = self._fetch(memory_id)
            if row is None:
                return False
            if hard:
                self._snapshot(row, "hard_delete")
                self._conn.execute(
                    "DELETE FROM memories WHERE memory_id = ? AND user_id = ?",
                    (memory_id, self.user_id),
                )
            else:
                self._snapshot(row, "delete")
                self._conn.execute(
                    "UPDATE memories SET status = 'deleted', updated_at = ?"
                    " WHERE memory_id = ? AND user_id = ?",
                    (_now_iso(), memory_id, self.user_id),
                )
            if not self._in_txn:
                self._commit()
            return True

    def restore(self, memory_id: str) -> bool:
        with self._lock:
            row = self._fetch(memory_id)
            if row is None:
                return False
            self._snapshot(row, "restore")
            self._conn.execute(
                "UPDATE memories SET status = 'active', updated_at = ?"
                " WHERE memory_id = ? AND user_id = ?",
                (_now_iso(), memory_id, self.user_id),
            )
            if not self._in_txn:
                self._commit()
            return True

    def search(
        self,
        query: str,
        *,
        types: Optional[List[str]] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        limit: int = 20,
        token_budget: int = 1200,
        include_superseded: bool = False,
    ) -> Dict[str, Any]:
        with self._lock:
            statuses = ["active"] if not include_superseded else ["active", "superseded"]
            where = ["user_id = ?", "status IN (%s)" % ",".join("?" for _ in statuses)]
            args: List[Any] = [self.user_id] + statuses

            if types:
                where.append("memory_type IN (%s)" % ",".join("?" for _ in types))
                args += list(types)
            if since:
                where.append("created_at >= ?")
                args.append(since)
            if until:
                where.append("created_at <= ?")
                args.append(until)

            fts_query = self._build_fts_query(query)
            candidates: Dict[int, sqlite3.Row] = {}
            fts_hit = False

            if fts_query:
                try:
                    sql_fts = (
                        "SELECT m.* FROM memories_fts"
                        " JOIN memories m ON m.rowid = memories_fts.rowid"
                        " WHERE memories_fts MATCH ? AND " + " AND ".join(where)
                    )
                    fts_rows = self._conn.execute(sql_fts, [fts_query] + args).fetchall()
                    for row in fts_rows:
                        candidates[row["memory_id"]] = row
                    fts_hit = bool(fts_rows)
                except sqlite3.OperationalError:
                    pass

            # LIKE 宽匹配作为兜底/补充：任一词命中即纳入候选，避免 FTS AND
            # 语义把只命中部分词的相关行漏掉。
            sql_like = "SELECT * FROM memories WHERE " + " AND ".join(where)
            like_args = list(args)
            like_terms = [p for p in re.split(r"\s+", (query or "").strip()) if p]
            if like_terms:
                clauses = " OR ".join(["content LIKE ?"] * len(like_terms))
                sql_like += " AND (" + clauses + ")"
                like_args += ["%" + t + "%" for t in like_terms]
            for row in self._conn.execute(sql_like, like_args).fetchall():
                candidates.setdefault(row["memory_id"], row)

            strategy = "hybrid" if fts_hit else ("like" if candidates else "like")
            candidates = list(candidates.values())

            qset = tokenize(query)
            scored: List[Dict[str, Any]] = []
            for row in candidates:
                d = self._row_to_dict(row)
                rel = jaccard(qset, tokenize(d["content"])) if qset else 0.5
                ent = jaccard(qset, set(d.get("related_entities") or []))
                rel = min(1.0, rel + 0.15 * ent)
                importance = float(d["importance"])
                recency = _recency_score(d["created_at"])
                freq = min(1.0, int(d["access_count"]) / 5.0)
                d["_score"] = (
                    0.55 * rel + 0.25 * importance + 0.10 * recency + 0.10 * freq
                )
                d["_rel"] = rel
                scored.append(d)

            scored.sort(key=lambda x: x["_score"], reverse=True)

            chosen: List[Dict[str, Any]] = []
            tokens_used = 0
            truncated = False
            for d in scored:
                t = int(d["tokens_estimate"])
                if chosen and tokens_used + t > token_budget:
                    truncated = True
                    continue
                chosen.append(d)
                tokens_used += t
                if len(chosen) >= limit:
                    if len(scored) > len(chosen):
                        truncated = True
                    break

            # 命中后刷新访问计数与最后访问时间（衰减只降权，不删除）。
            now = _now_iso()
            for d in chosen:
                self._conn.execute(
                    "UPDATE memories SET access_count = access_count + 1, last_accessed_at = ?"
                    " WHERE memory_id = ? AND user_id = ?",
                    (now, d["memory_id"], self.user_id),
                )
            if chosen:
                self._conn.commit()

            for d in chosen:
                d.pop("_score", None)
                d.pop("_rel", None)

            return {
                "items": chosen,
                "total": len(scored),
                "tokens_used": tokens_used,
                "truncated": truncated,
                "strategy": strategy,
            }

    def list(
        self,
        *,
        types: Optional[List[str]] = None,
        status: Optional[str] = "active",
        limit: int = 100,
        offset: int = 0,
        since: Optional[str] = None,
        until: Optional[str] = None,
        q: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            where = ["user_id = ?"]
            args: List[Any] = [self.user_id]
            if status is not None:
                where.append("status = ?")
                args.append(status)
            if types:
                where.append("memory_type IN (%s)" % ",".join("?" for _ in types))
                args += list(types)
            if since:
                where.append("created_at >= ?")
                args.append(since)
            if until:
                where.append("created_at <= ?")
                args.append(until)
            if q and q.strip():
                where.append("content LIKE ?")
                args.append("%" + q.strip() + "%")

            total = self._conn.execute(
                "SELECT COUNT(*) AS c FROM memories WHERE " + " AND ".join(where), args
            ).fetchone()["c"]

            rows = self._conn.execute(
                "SELECT * FROM memories WHERE " + " AND ".join(where)
                + " ORDER BY updated_at DESC LIMIT ? OFFSET ?",
                args + [limit, offset],
            ).fetchall()
            return {"items": [self._row_to_dict(r) for r in rows], "total": int(total)}

    def get_history(self, memory_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM memory_history WHERE memory_id = ? AND user_id = ?"
                " ORDER BY history_id ASC",
                (memory_id, self.user_id),
            ).fetchall()
            out: List[Dict[str, Any]] = []
            for row in rows:
                d = dict(row)
                try:
                    d["snapshot"] = json.loads(d["snapshot"])
                except (ValueError, TypeError):
                    pass
                out.append(d)
            return out

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT memory_type, status, COUNT(*) AS c FROM memories"
                " WHERE user_id = ? GROUP BY memory_type, status",
                (self.user_id,),
            ).fetchall()
            by_type: Dict[str, int] = {}
            by_status: Dict[str, int] = {}
            total = 0
            for row in rows:
                total += int(row["c"])
                by_type[row["memory_type"]] = by_type.get(row["memory_type"], 0) + int(row["c"])
                by_status[row["status"]] = by_status.get(row["status"], 0) + int(row["c"])
            db_bytes = 0
            if self.db_path != ":memory:":
                try:
                    db_bytes = os.path.getsize(self.db_path)
                except OSError:
                    db_bytes = 0
            return {"total": total, "by_type": by_type, "by_status": by_status,
                    "db_bytes": db_bytes}

    def export_all(self) -> Dict[str, Any]:
        """导出本用户全部记忆（含 deleted）。除 user_id 条件外不做状态过滤。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM memories WHERE user_id = ? ORDER BY created_at ASC",
                (self.user_id,),
            ).fetchall()
            return {
                "schema_version": 1,
                "user_id": self.user_id,
                "exported_at": _now_iso(),
                "memories": [self._row_to_dict(r) for r in rows],
            }

    def import_all(self, data: Dict[str, Any], *, dry_run: bool = False) -> Dict[str, Any]:
        added = skipped = updated = 0
        rows = list((data or {}).get("memories") or [])
        with self._lock:
            if not dry_run:
                self._begin()
            try:
                for r in rows:
                    mid = r.get("memory_id")
                    ext = r.get("external_id")
                    src = r.get("source") or "chat"
                    existing = self._fetch(mid) if mid else None
                    if existing is None and ext:
                        existing = self._fetch_by_ext(src, str(ext))

                    if existing is not None:
                        if mid and existing["memory_id"] == mid:
                            updated += 1
                            if not dry_run:
                                self._snapshot(existing, "import_update")
                                self._conn.execute(
                                    "UPDATE memories SET content = ?, importance = ?,"
                                    " confidence = ?, sensitivity = ?, structured_data = ?,"
                                    " updated_at = ? WHERE memory_id = ? AND user_id = ?",
                                    (
                                        r.get("content", existing["content"]),
                                        r.get("importance", existing["importance"]),
                                        r.get("confidence", existing["confidence"]),
                                        r.get("sensitivity", existing["sensitivity"]),
                                        json.dumps(r.get("structured_data") or {},
                                                   ensure_ascii=False),
                                        _now_iso(), mid, self.user_id,
                                    ),
                                )
                        else:
                            skipped += 1
                        continue

                    if dry_run:
                        added += 1
                        continue

                    now = _now_iso()
                    self._conn.execute(
                        """INSERT INTO memories (
                            memory_id, user_id, memory_type, content, content_ngram,
                            structured_data, source, external_id, created_at, updated_at,
                            last_accessed_at, importance, confidence, sensitivity, status,
                            related_entities, supersedes, embedding_version, access_count
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            mid or ("m_" + uuid.uuid4().hex),
                            self.user_id,
                            r.get("memory_type", "semantic"),
                            r.get("content", ""),
                            ngram_expand(r.get("content", "")),
                            json.dumps(r.get("structured_data") or {}, ensure_ascii=False),
                            src, (str(ext) if ext is not None else None),
                            r.get("created_at") or now, now, now,
                            r.get("importance", 0.5), r.get("confidence", 0.7),
                            r.get("sensitivity", "normal"),
                            r.get("status", "active"),
                            json.dumps(r.get("related_entities") or [], ensure_ascii=False),
                            r.get("supersedes"), "", int(r.get("access_count", 0)),
                        ),
                    )
                    added += 1

                if not dry_run:
                    self._commit()
            except Exception:
                if not dry_run:
                    self._rollback()
                raise
        return {"added": added, "skipped": skipped, "updated": updated}

    def find_conflicts(
        self, memory_type: str, content: str, threshold: float = 0.75
    ) -> List[Dict[str, Any]]:
        self._validate_type(memory_type)
        content = (content or "").strip()
        if not content:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM memories WHERE user_id = ? AND memory_type = ?"
                " AND status = 'active'",
                (self.user_id, memory_type),
            ).fetchall()
            out: List[Dict[str, Any]] = []
            for row in rows:
                sim = self._similarity(content, [], row)
                if sim >= threshold:
                    d = self._row_to_dict(row)
                    d["similarity"] = round(sim, 4)
                    out.append(d)
            out.sort(key=lambda x: x["similarity"], reverse=True)
            return out

    def supersede(self, old_id: str, new_id: str) -> bool:
        with self._lock:
            old = self._fetch(old_id)
            new = self._fetch(new_id)
            if old is None or new is None:
                return False
            self._snapshot(old, "supersede")
            self._snapshot(new, "supersede")
            now = _now_iso()
            self._conn.execute(
                "UPDATE memories SET status = 'superseded', updated_at = ?"
                " WHERE memory_id = ? AND user_id = ?",
                (now, old_id, self.user_id),
            )
            self._conn.execute(
                "UPDATE memories SET supersedes = ?, updated_at = ?"
                " WHERE memory_id = ? AND user_id = ?",
                (old_id, now, new_id, self.user_id),
            )
            if not self._in_txn:
                self._commit()
            return True

    # ------------------------- 迁移专用内部入口 ------------------------- #

    def insert_legacy(
        self,
        memory_type: str,
        content: str,
        *,
        source: str,
        external_id: str,
        structured: Optional[Dict[str, Any]] = None,
        entities: Optional[List[str]] = None,
        created_at: Optional[str] = None,
        importance: float = 0.5,
        confidence: float = 0.6,
        sensitivity: str = "normal",
    ) -> Dict[str, Any]:
        """迁移专用：允许保留旧数据的 ts 作为 created_at，其余校验同 add。"""
        self._validate_type(memory_type)
        content = self._validate_content(content)
        entities = list(entities or [])
        now = _now_iso()
        memory_id = "m_" + uuid.uuid4().hex
        self._conn.execute(
            """INSERT INTO memories (
                memory_id, user_id, memory_type, content, content_ngram,
                structured_data, source, external_id, created_at, updated_at,
                last_accessed_at, importance, confidence, sensitivity, status,
                related_entities, supersedes, embedding_version, access_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                memory_id, self.user_id, memory_type, content, ngram_expand(content),
                json.dumps(structured or {}, ensure_ascii=False), source, str(external_id),
                created_at or now, now, now, float(importance), float(confidence),
                sensitivity, "active", json.dumps(entities, ensure_ascii=False),
                None, "", 0,
            ),
        )
        row = self.get(memory_id)
        assert row is not None
        return row

    def close(self) -> None:
        with self._lock:
            self._conn.close()
