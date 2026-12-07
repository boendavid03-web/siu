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

from .schema import ManifestError, validate_manifest, validate_record
from .versions import VersionArchive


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
        self._archive = VersionArchive(self._connect)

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
                self._archive.snapshot(uid, mid, version, normalized, conn=conn)
        except sqlite3.Error as exc:
            raise RuntimeError("创建模块失败：%s" % exc) from exc
        module = self.get_module(uid, mid)
        assert module is not None
        return module

    def update_module(self, uid: str, mid: str, manifest: dict) -> dict | None:
        normalized = validate_manifest(manifest)
        requested_version = normalized["version"]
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
                old_manifest = json.loads(row["manifest_json"])
                if requested_version == old_version:
                    raise ValueError("version_must_change")

                now = _now()
                # 回滚到旧版本后再升级：请求号可能已被历史版本占用，避让到一个
                # 未被不同内容占用的新版本号；旧版本行原样保留，可作历史查看。
                new_version = self._archive.free_version(
                    conn, uid, mid, requested_version, normalized)
                if new_version != requested_version:
                    normalized["version"] = new_version

                # 先把旧状态写为版本快照（非破坏，已存在且一致则幂等），
                # 再写入新版本快照；快照不可变，冲突会抛 VersionSnapshotConflictError。
                self._archive.snapshot(uid, mid, old_version, old_manifest,
                                        created_at=row["created_at"], conn=conn)
                self._archive.snapshot(uid, mid, new_version, normalized,
                                        created_at=now, conn=conn)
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
        return self._archive.list_versions(uid, mid)

    def rollback(self, uid: str, mid: str, version: str) -> dict | None:
        """非破坏回滚：恢复到该版本快照；不删版本行、不删记录。"""
        restored = self._archive.rollback(uid, mid, version)
        if restored is None:
            return None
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

    @staticmethod
    def _known_field_keys(manifest: dict) -> set[str]:
        """当前 Schema 认识的字段 key 集合。"""
        schema = manifest.get("schema")
        fields = schema.get("fields") if isinstance(schema, dict) else None
        if not isinstance(fields, list):
            return set()
        return {f["key"] for f in fields
                if isinstance(f, dict) and isinstance(f.get("key"), str)}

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

        known = self._known_field_keys(manifest)

        # ① 历史遗留：旧版本写入、当前 Schema 已不认识的字段。原样保留，
        #    不参与校验，更新后随记录一起写回（回滚视角下不丢旧数据）。
        legacy = {k: v for k, v in existing.items() if k not in known}

        # ② 外部输入：请求体里带来的未知键属于注入尝试，继续丢弃——
        #    只把当前 Schema 认识的字段交给校验器，未知键既不校验也不落库。
        candidate = {k: existing[k] for k in known if k in existing}
        if isinstance(data, dict):
            for k in known:
                if k in data:
                    candidate[k] = data[k]
        cleaned, errors = validate_record(manifest, candidate, partial=True)
        if errors:
            raise ManifestError("记录不合法", errors=list(errors.values()),
                                fields=errors)

        record = dict(cleaned)
        record.update(legacy)

        try:
            with self._connect() as conn:
                conn.execute(
                    "UPDATE studio_records SET data_json = ?, updated_at = ? "
                    "WHERE user_id = ? AND module_id = ? AND rid = ?",
                    (json.dumps(record, ensure_ascii=False), _now(),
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
