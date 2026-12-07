# -*- coding: utf-8 -*-
"""SIU 2.3 Studio · 版本存档 / 列表 / 非破坏回滚（冻结契约 §4）。

从 :mod:`siu_studio.store` 抽出的版本子域：
- ``studio_versions`` 表永久保留每次安装 / 升级的快照；
- 回滚只改 ``studio_modules`` 的指针，**不删版本行、不删记录**；
- 所有 SQL 同时带 ``user_id`` 与 ``module_id``，跨账号返回 None / 空，不泄露存在性。

``connect`` 是返回已打开 ``sqlite3.Connection`` 的可调用对象（由 store 注入，
保证每方法独立连接、WAL、建表），本类不自己开连接。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Callable


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class VersionArchive:
    """版本快照的存档、列举、当前版本与回滚。"""

    def __init__(self, connect: Callable[[], sqlite3.Connection]) -> None:
        self._connect = connect

    # ------------------------------------------------------------ 快照

    def snapshot(self, uid: str, mid: str, version: str,
                 manifest_dict: dict, *, created_at: str | None = None,
                 conn: sqlite3.Connection | None = None) -> None:
        """把一份 manifest 写入版本快照（已存在则覆盖同版本行）。

        ``conn`` 可选：调用方已有打开的连接时复用，避免并发第二个写连接
        造成 WAL 锁；不传则自己开一条独立连接。
        """
        if isinstance(manifest_dict, dict):
            payload = json.dumps(manifest_dict, ensure_ascii=False)
        else:
            payload = str(manifest_dict)
        ts = created_at or _now()
        own = conn is None
        try:
            db = conn if conn is not None else self._connect()
            db.execute(
                "INSERT OR REPLACE INTO studio_versions "
                "(user_id, module_id, version, manifest_json, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (uid, mid, version, payload, ts),
            )
            if own:
                db.commit()
                db.close()
        except sqlite3.Error as exc:
            if own:
                try:
                    db.close()
                except sqlite3.Error:
                    pass
            raise RuntimeError("写入版本快照失败：%s" % exc) from exc

    # ------------------------------------------------------------ 列举

    def list_versions(self, uid: str, mid: str) -> list[dict]:
        """返回 [{version, created_at, active, is_current}]；模块不存在返回 []。"""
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

    def current(self, uid: str, mid: str) -> str | None:
        """当前版本号；模块不存在或跨账号返回 None。"""
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT current_version FROM studio_modules "
                    "WHERE user_id = ? AND module_id = ?",
                    (uid, mid),
                ).fetchone()
                return None if row is None else row["current_version"]
        except sqlite3.Error as exc:
            raise RuntimeError("读取当前版本失败：%s" % exc) from exc

    # ------------------------------------------------------------ 回滚

    def rollback(self, uid: str, mid: str, version: str) -> str | None:
        """非破坏回滚到指定版本快照。

        成功返回恢复后的版本号；版本不存在 / 模块不属于该账号返回 None。
        不删除任何版本行，不删除任何记录。
        """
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
                return version
        except sqlite3.Error as exc:
            raise RuntimeError("回滚失败：%s" % exc) from exc
