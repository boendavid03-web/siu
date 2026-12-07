# -*- coding: utf-8 -*-
"""SIU 2.3 Studio · SQLite 存储层（契约 §2.5）。

- 标准库 sqlite3，WAL 模式；每个方法自己开关一条连接（线程安全）。
- 所有读写 SQL 同时带 user_id 与 module_id；跨用户访问返回 None / 空，不泄露存在性。
- 不包含任何 HTTP 相关代码。
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .manifest import ManifestError, validate_manifest, validate_record


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_modules (
    user_id       TEXT NOT NULL,
    module_id     TEXT NOT NULL,
    manifest_json TEXT NOT NULL,
    current_version TEXT NOT NULL,
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY (user_id, module_id)
);
CREATE TABLE IF NOT EXISTS studio_versions (
    user_id       TEXT NOT NULL,
    module_id     TEXT NOT NULL,
    version       TEXT NOT NULL,
    manifest_json TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    PRIMARY KEY (user_id, module_id, version)
);
CREATE TABLE IF NOT EXISTS studio_records (
    user_id    TEXT NOT NULL,
    module_id  TEXT NOT NULL,
    rid        TEXT NOT NULL,
    data_json  TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, module_id, rid)
);
"""


class StudioStore:
    """模块 / 版本 / 记录的本地持久化，按 user_id 严格隔离。"""

    def __init__(self, db_path: Path | str) -> None:
        self._db_path = str(db_path)

    # ------------------------------------------------------------ 连接管理

    def _connect(self) -> sqlite3.Connection:
        try:
            conn = sqlite3.connect(self._db_path)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
            return conn
        except sqlite3.Error as exc:
            raise RuntimeError("打开存储失败：%s" % exc) from exc

    @staticmethod
    def _summary(row: sqlite3.Row, record_count: int | None = None) -> dict:
        manifest = json.loads(row["manifest_json"])
        return {
            "id": row["module_id"],
            "name": manifest.get("name", ""),
            "version": row["current_version"],
            "board": manifest.get("board", "work"),
            "kind": manifest.get("kind", ""),
            "description": manifest.get("description", ""),
            "active": bool(row["active"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "record_count": record_count if record_count is not None else 0,
        }

    # ------------------------------------------------------------ 模块

    def list_modules(self, uid: str) -> list[dict]:
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM studio_modules WHERE user_id = ? "
                    "ORDER BY updated_at DESC",
                    (uid,),
                ).fetchall()
                result: list[dict] = []
                for row in rows:
                    count = conn.execute(
                        "SELECT COUNT(*) AS n FROM studio_records "
                        "WHERE user_id = ? AND module_id = ?",
                        (uid, row["module_id"]),
                    ).fetchone()["n"]
                    result.append(self._summary(row, count))
                return result
        except sqlite3.Error as exc:
            raise RuntimeError("列出模块失败：%s" % exc) from exc

    def get_module(self, uid: str, mid: str) -> dict | None:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM studio_modules "
                    "WHERE user_id = ? AND module_id = ?",
                    (uid, mid),
                ).fetchone()
                if row is None:
                    return None
                count = conn.execute(
                    "SELECT COUNT(*) AS n FROM studio_records "
                    "WHERE user_id = ? AND module_id = ?",
                    (uid, mid),
                ).fetchone()["n"]
                summary = self._summary(row, count)
                summary["manifest"] = json.loads(row["manifest_json"])
                return summary
        except sqlite3.Error as exc:
            raise RuntimeError("读取模块失败：%s" % exc) from exc

    def create_module(self, uid: str, manifest: dict) -> dict:
        normalized = validate_manifest(manifest)
        mid = normalized["id"]
        version = normalized["version"]
        now = _now()
        try:
            with self._connect() as conn:
                existing = conn.execute(
                    "SELECT 1 FROM studio_modules "
                    "WHERE user_id = ? AND module_id = ?",
                    (uid, mid),
                ).fetchone()
                if existing is not None:
                    raise ValueError("module_exists")

                conn.execute(
                    "INSERT INTO studio_modules "
                    "(user_id, module_id, manifest_json, current_version, "
                    " active, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, 1, ?, ?)",
                    (uid, mid, json.dumps(normalized, ensure_ascii=False),
                     version, now, now),
                )
                conn.execute(
                    "INSERT INTO studio_versions "
                    "(user_id, module_id, version, manifest_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (uid, mid, version,
                     json.dumps(normalized, ensure_ascii=False), now),
                )
        except sqlite3.Error as exc:
            raise RuntimeError("创建模块失败：%s" % exc) from exc
        module = self.get_module(uid, mid)
        assert module is not None
        return module

    def update_module(self, uid: str, mid: str, manifest: dict) -> dict | None:
        normalized = validate_manifest(manifest)
        new_version = normalized["version"]
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM studio_modules "
                    "WHERE user_id = ? AND module_id = ?",
                    (uid, mid),
                ).fetchone()
                if row is None:
                    return None

                old_version = row["current_version"]
                old_manifest = row["manifest_json"]
                if new_version == old_version:
                    raise ValueError("version_must_change")

                now = _now()
                # 先把旧状态写为版本快照（非破坏），再写入新版本快照
                conn.execute(
                    "INSERT OR REPLACE INTO studio_versions "
                    "(user_id, module_id, version, manifest_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (uid, mid, old_version, old_manifest, row["created_at"]),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO studio_versions "
                    "(user_id, module_id, version, manifest_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (uid, mid, new_version,
                     json.dumps(normalized, ensure_ascii=False), now),
                )
                conn.execute(
                    "UPDATE studio_modules SET manifest_json = ?, "
                    "current_version = ?, updated_at = ? "
                    "WHERE user_id = ? AND module_id = ?",
                    (json.dumps(normalized, ensure_ascii=False), new_version,
                     now, uid, mid),
                )
        except sqlite3.Error as exc:
            raise RuntimeError("更新模块失败：%s" % exc) from exc
        return self.get_module(uid, mid)

    def set_active(self, uid: str, mid: str, active: bool) -> dict | None:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT 1 FROM studio_modules "
                    "WHERE user_id = ? AND module_id = ?",
                    (uid, mid),
                ).fetchone()
                if row is None:
                    return None
                conn.execute(
                    "UPDATE studio_modules SET active = ?, updated_at = ? "
                    "WHERE user_id = ? AND module_id = ?",
                    (1 if active else 0, _now(), uid, mid),
                )
        except sqlite3.Error as exc:
            raise RuntimeError("切换模块状态失败：%s" % exc) from exc
        return self.get_module(uid, mid)

    def delete_module(self, uid: str, mid: str, *,
                      purge_data: bool = False) -> bool:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT 1 FROM studio_modules "
                    "WHERE user_id = ? AND module_id = ?",
                    (uid, mid),
                ).fetchone()
                if row is None:
                    return False
                if purge_data:
                    conn.execute(
                        "DELETE FROM studio_records "
                        "WHERE user_id = ? AND module_id = ?", (uid, mid))
                    conn.execute(
                        "DELETE FROM studio_versions "
                        "WHERE user_id = ? AND module_id = ?", (uid, mid))
                conn.execute(
                    "DELETE FROM studio_modules "
                    "WHERE user_id = ? AND module_id = ?", (uid, mid))
                return True
        except sqlite3.Error as exc:
            raise RuntimeError("删除模块失败：%s" % exc) from exc

    # ------------------------------------------------------------ 版本

    def list_versions(self, uid: str, mid: str) -> list[dict]:
        try:
            with self._connect() as conn:
                module = conn.execute(
                    "SELECT active, current_version FROM studio_modules "
                    "WHERE user_id = ? AND module_id = ?",
                    (uid, mid),
                ).fetchone()
                if module is None:
                    return []
                rows = conn.execute(
                    "SELECT version, created_at FROM studio_versions "
                    "WHERE user_id = ? AND module_id = ? "
                    "ORDER BY created_at ASC, version ASC",
                    (uid, mid),
                ).fetchall()
                return [{
                    "version": row["version"],
                    "created_at": row["created_at"],
                    "active": bool(module["active"]),
                    "is_current": row["version"] == module["current_version"],
                } for row in rows]
        except sqlite3.Error as exc:
            raise RuntimeError("列出版本失败：%s" % exc) from exc

    def rollback(self, uid: str, mid: str, version: str) -> dict | None:
        """非破坏回滚：恢复到该版本快照；不删版本行、不删记录。"""
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT manifest_json FROM studio_versions "
                    "WHERE user_id = ? AND module_id = ? AND version = ?",
                    (uid, mid, version),
                ).fetchone()
                if row is None:
                    return None
                owned = conn.execute(
                    "SELECT 1 FROM studio_modules "
                    "WHERE user_id = ? AND module_id = ?",
                    (uid, mid),
                ).fetchone()
                if owned is None:
                    return None
                conn.execute(
                    "UPDATE studio_modules SET manifest_json = ?, "
                    "current_version = ?, updated_at = ? "
                    "WHERE user_id = ? AND module_id = ?",
                    (row["manifest_json"], version, _now(), uid, mid),
                )
        except sqlite3.Error as exc:
            raise RuntimeError("回滚失败：%s" % exc) from exc
        return self.get_module(uid, mid)

    # ------------------------------------------------------------ 记录

    def list_records(self, uid: str, mid: str, *, limit: int = 50,
                     offset: int = 0, q: str = "") -> dict | None:
        try:
            limit = max(0, int(limit))
            offset = max(0, int(offset))
        except (TypeError, ValueError):
            limit, offset = 50, 0
        try:
            with self._connect() as conn:
                owned = conn.execute(
                    "SELECT 1 FROM studio_modules "
                    "WHERE user_id = ? AND module_id = ?",
                    (uid, mid),
                ).fetchone()
                if owned is None:
                    return None

                where = "user_id = ? AND module_id = ?"
                params: list[Any] = [uid, mid]
                if q:
                    where += " AND data_json LIKE ?"
                    params.append("%" + q + "%")

                total = conn.execute(
                    "SELECT COUNT(*) AS n FROM studio_records WHERE " + where,
                    params,
                ).fetchone()["n"]
                rows = conn.execute(
                    "SELECT rid, data_json, created_at, updated_at "
                    "FROM studio_records WHERE " + where +
                    " ORDER BY created_at ASC, rid ASC LIMIT ? OFFSET ?",
                    params + [limit, offset],
                ).fetchall()
                items = [{
                    "rid": row["rid"],
                    "data": json.loads(row["data_json"]),
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                } for row in rows]
                return {"items": items, "total": total}
        except sqlite3.Error as exc:
            raise RuntimeError("列出记录失败：%s" % exc) from exc

    def create_record(self, uid: str, mid: str, data: dict) -> dict | None:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT manifest_json FROM studio_modules "
                    "WHERE user_id = ? AND module_id = ?",
                    (uid, mid),
                ).fetchone()
                if row is None:
                    return None
                manifest = json.loads(row["manifest_json"])
        except sqlite3.Error as exc:
            raise RuntimeError("读取模块失败：%s" % exc) from exc

        cleaned, errors = validate_record(manifest, data)
        if errors:
            raise ManifestError("记录不合法", errors=list(errors.values()),
                                fields=errors)

        rid = uuid.uuid4().hex[:12]
        now = _now()
        try:
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO studio_records "
                    "(user_id, module_id, rid, data_json, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (uid, mid, rid, json.dumps(cleaned, ensure_ascii=False),
                     now, now),
                )
        except sqlite3.Error as exc:
            raise RuntimeError("写入记录失败：%s" % exc) from exc
        return self.get_record(uid, mid, rid)

    def get_record(self, uid: str, mid: str, rid: str) -> dict | None:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT rid, data_json, created_at, updated_at "
                    "FROM studio_records "
                    "WHERE user_id = ? AND module_id = ? AND rid = ?",
                    (uid, mid, rid),
                ).fetchone()
                if row is None:
                    return None
                return {
                    "rid": row["rid"],
                    "data": json.loads(row["data_json"]),
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
        except sqlite3.Error as exc:
            raise RuntimeError("读取记录失败：%s" % exc) from exc

    def update_record(self, uid: str, mid: str, rid: str,
                      data: dict) -> dict | None:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT r.data_json, m.manifest_json FROM studio_records r "
                    "JOIN studio_modules m "
                    "ON m.user_id = r.user_id AND m.module_id = r.module_id "
                    "WHERE r.user_id = ? AND r.module_id = ? AND r.rid = ?",
                    (uid, mid, rid),
                ).fetchone()
                if row is None:
                    return None
                existing = json.loads(row["data_json"])
                manifest = json.loads(row["manifest_json"])
        except sqlite3.Error as exc:
            raise RuntimeError("读取记录失败：%s" % exc) from exc

        merged = dict(existing)
        if isinstance(data, dict):
            merged.update(data)
        cleaned, errors = validate_record(manifest, merged, partial=True)
        if errors:
            raise ManifestError("记录不合法", errors=list(errors.values()),
                                fields=errors)

        try:
            with self._connect() as conn:
                conn.execute(
                    "UPDATE studio_records SET data_json = ?, updated_at = ? "
                    "WHERE user_id = ? AND module_id = ? AND rid = ?",
                    (json.dumps(cleaned, ensure_ascii=False), _now(),
                     uid, mid, rid),
                )
        except sqlite3.Error as exc:
            raise RuntimeError("更新记录失败：%s" % exc) from exc
        return self.get_record(uid, mid, rid)

    def delete_record(self, uid: str, mid: str, rid: str) -> bool:
        try:
            with self._connect() as conn:
                cur = conn.execute(
                    "DELETE FROM studio_records "
                    "WHERE user_id = ? AND module_id = ? AND rid = ?",
                    (uid, mid, rid),
                )
                return cur.rowcount > 0
        except sqlite3.Error as exc:
            raise RuntimeError("删除记录失败：%s" % exc) from exc
