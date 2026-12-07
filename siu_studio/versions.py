# -*- coding: utf-8 -*-
"""SIU 2.3 Studio · 版本存档 / 列表 / 非破坏回滚（冻结契约 §4）。

从 :mod:`siu_studio.store` 抽出的版本子域：
- ``studio_versions`` 表永久保留每次安装 / 升级的快照；**历史不可变**：
  同一 ``(user_id, module_id, version)`` 只允许一份 manifest —— 重复写相同内容
  幂等返回（不重写、不改时间戳），写不同内容直接抛
  :class:`VersionSnapshotConflictError`，绝不覆盖旧行；
- 回滚只改 ``studio_modules`` 的指针，**不删版本行、不删记录**；
- 所有 SQL 同时带 ``user_id`` 与 ``module_id``，跨账号返回 None / 空，不泄露存在性。

不可变性在数据库层被强制：主键 ``(user_id, module_id, version)`` 保证同号只有一行，
写入路径只有 ``INSERT``（无 ``OR REPLACE`` / ``UPDATE``），冲突在 Python 侧比对后
抛出带中文原因的自定义异常。

``connect`` 是返回已打开 ``sqlite3.Connection`` 的可调用对象（由 store 注入，
保证每方法独立连接、WAL、建表），本类不自己开连接。
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Callable


_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _bump_patch(version: str) -> str:
    """``x.y.z`` → ``x.y.(z+1)``；非法版本号回退到 ``0.1.0``。"""
    m = _VERSION_RE.match(str(version or "").strip())
    if not m:
        return "0.1.0"
    major, minor, patch = m.groups()
    return f"{major}.{minor}.{int(patch) + 1}"


def _manifest_content_equal(stored_json: str, incoming: dict) -> bool:
    """忽略 ``version`` 字段后比较两份 manifest 内容是否一致。

    快照行里的 manifest 自带 version 字段；避让版本号时候选号与请求号不同，
    比较内容不应被这个字段干扰，因此两边都剥掉 ``version`` 再比 dict。
    """
    try:
        stored = json.loads(stored_json)
    except (TypeError, ValueError):
        return False
    if not isinstance(stored, dict):
        return stored_json == json.dumps(
            incoming, ensure_ascii=False, sort_keys=True)
    stored_view = {k: v for k, v in stored.items() if k != "version"}
    incoming_view = {k: v for k, v in incoming.items() if k != "version"}
    return stored_view == incoming_view


class VersionSnapshotConflictError(RuntimeError):
    """同一账号 / 模块 / 版本号已存在**另一份** manifest，拒绝覆盖。

    - ``user_id`` / ``module_id`` / ``version``: 命中的定位三元组
    - ``reason``: 中文原因
    """

    def __init__(self, uid: str, mid: str, version: str, reason: str) -> None:
        self.user_id = uid
        self.module_id = mid
        self.version = version
        self.reason = reason
        super().__init__(
            "版本 %s（账号 %s，模块 %s）不可被覆盖：%s"
            % (version, uid, mid, reason))


class VersionArchive:
    """版本快照的存档、列举、当前版本与回滚。"""

    def __init__(self, connect: Callable[[], sqlite3.Connection]) -> None:
        self._connect = connect

    # ------------------------------------------------------------ 快照

    def snapshot(self, uid: str, mid: str, version: str,
                 manifest_dict: dict, *, created_at: str | None = None,
                 conn: sqlite3.Connection | None = None) -> None:
        """写入不可变版本快照。

        - 同三元组无记录 → ``INSERT`` 一行；
        - 已有记录且 manifest 一致 → 幂等返回，不重写、不改 ``created_at``；
        - 已有记录但 manifest 不同 → 抛 :class:`VersionSnapshotConflictError`，
          库中原行保持原样，不覆盖。

        ``conn`` 可选：调用方已有打开的连接时复用，避免并发第二个写连接
        造成 WAL 锁；不传则自己开一条独立连接。
        """
        if isinstance(manifest_dict, dict):
            payload = json.dumps(manifest_dict, ensure_ascii=False)
        else:
            payload = str(manifest_dict)
        ts = created_at or _now()
        own = conn is None
        db: sqlite3.Connection | None = None
        try:
            db = conn if conn is not None else self._connect()
            existing = db.execute(
                "SELECT manifest_json FROM studio_versions "
                "WHERE user_id = ? AND module_id = ? AND version = ?",
                (uid, mid, version),
            ).fetchone()
            if existing is not None:
                if isinstance(manifest_dict, dict) and _manifest_content_equal(
                        existing["manifest_json"], manifest_dict):
                    return  # 幂等：内容一致，保留原快照与原时间戳
                raise VersionSnapshotConflictError(
                    uid, mid, version,
                    "库中已存在另一份 manifest，历史版本不可变，拒绝覆盖")

            try:
                db.execute(
                    "INSERT INTO studio_versions "
                    "(user_id, module_id, version, manifest_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (uid, mid, version, payload, ts),
                )
            except sqlite3.IntegrityError:
                # 并发下另一写连接抢先插入：复读比对，一致视为幂等，否则冲突
                again = db.execute(
                    "SELECT manifest_json FROM studio_versions "
                    "WHERE user_id = ? AND module_id = ? AND version = ?",
                    (uid, mid, version),
                ).fetchone()
                if again is None or not (
                        isinstance(manifest_dict, dict) and _manifest_content_equal(
                            again["manifest_json"], manifest_dict)):
                    raise VersionSnapshotConflictError(
                        uid, mid, version,
                        "并发写入下该版本号已被占用，历史版本不可变，拒绝覆盖")
            if own:
                db.commit()
                db.close()
        except VersionSnapshotConflictError:
            if own and db is not None:
                try:
                    db.close()
                except sqlite3.Error:
                    pass
            raise
        except sqlite3.Error as exc:
            if own and db is not None:
                try:
                    db.close()
                except sqlite3.Error:
                    pass
            raise RuntimeError("写入版本快照失败：%s" % exc) from exc

    def get_snapshot(self, uid: str, mid: str, version: str) -> dict | None:
        """读回某版本快照的 manifest；不存在 / 跨账号返回 None。"""
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT manifest_json FROM studio_versions "
                    "WHERE user_id = ? AND module_id = ? AND version = ?",
                    (uid, mid, version),
                ).fetchone()
                if row is None:
                    return None
                return json.loads(row["manifest_json"])
        except sqlite3.Error as exc:
            raise RuntimeError("读取版本快照失败：%s" % exc) from exc

    def free_version(self, conn: sqlite3.Connection, uid: str, mid: str,
                     requested: str, manifest: dict) -> str:
        """返回一个未被**不同内容**占用的版本号。

        回滚到旧版本后再次升级，模型 / 本地规则按当前号 patch+1，可能撞到历史
        已占用的版本号；这里从 ``requested`` 起递增 patch 位，直到找到空号，
        或落到一份与当前内容一致的幂等快照号上。已占用的旧行原样保留。
        """
        candidate = requested
        guard = 0
        while True:
            row = conn.execute(
                "SELECT manifest_json FROM studio_versions "
                "WHERE user_id = ? AND module_id = ? AND version = ?",
                (uid, mid, candidate),
            ).fetchone()
            if row is None:
                return candidate
            if _manifest_content_equal(row["manifest_json"], manifest):
                return candidate
            candidate = _bump_patch(candidate)
            guard += 1
            if guard > 1000:
                raise RuntimeError(
                    "版本号已耗尽：%s 之后的 patch 位均被历史版本占用" % requested)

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
