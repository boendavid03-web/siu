# -*- coding: utf-8 -*-
"""SIU 2.1 隐私策略持久化（后端权威，而不是 localStorage）。

一个用户一行，存 JSON。语义：

- ``allow_memory``：长期记忆是否允许参与模型推理（总闸）。
- ``allowed_memory_types``：允许发送的记忆类型白名单；空数组 = 一类都不发。
- ``remote_sensitivity``：允许发送到**远程**模型的敏感级别子集
  （默认只有 normal，private / sensitive 不出本机）。
- ``local_sensitivity``：本机模型允许的级别（默认全放行）。
- ``temporary_grants``：临时授权 ``[{"scope": "remote:private", "until": ISO}]``；
  到期自动失效，不写回设置。
- ``policy``：``normal / private / sensitive``，前端展示用的整体档位；
  写入时会同步推导 remote_sensitivity。

隐私策略属于"用户控制权"的一部分：所有判断都在后端执行，前端只展示。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime

MEMORY_TYPES = ("semantic", "episodic", "preference", "goal", "task",
                "reflection", "interaction")
SENSITIVITIES = ("normal", "private", "sensitive")

DEFAULT_SETTINGS = {
    "allow_memory": True,
    "allowed_memory_types": list(MEMORY_TYPES),
    "remote_sensitivity": ["normal"],
    "local_sensitivity": list(SENSITIVITIES),
    "temporary_grants": [],
    "policy": "normal",
}

_POLICY_REMOTE = {
    "normal": ["normal"],
    "private": ["normal"],
    "sensitive": ["normal"],
}


def _now_iso():
    return datetime.now().replace(microsecond=0).isoformat()


def _parse_dt(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
        return dt.replace(tzinfo=None) if dt.tzinfo else dt
    except ValueError:
        return None


class PrivacySettingsStore:
    """按 user_id 隔离的隐私设置。"""

    def __init__(self, db_path, user_id):
        if not user_id or not str(user_id).strip():
            raise ValueError("user_id 必填")
        self.db_path = str(db_path)
        self.user_id = str(user_id)
        self._lock = threading.RLock()
        self._conn = None
        self._ensure_dir()
        self._init_schema()

    def _ensure_dir(self):
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)

    def _connect(self):
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def _init_schema(self):
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS privacy_settings (
                    user_id     TEXT PRIMARY KEY,
                    data        TEXT NOT NULL,
                    updated_at  TEXT NOT NULL
                )
                """
            )
            conn.commit()

    # ------------------------------------------------------------------

    def get(self):
        with self._lock:
            row = self._connect().execute(
                "SELECT data, updated_at FROM privacy_settings WHERE user_id = ?",
                (self.user_id,),
            ).fetchone()
        if row is None:
            return dict(DEFAULT_SETTINGS)
        try:
            data = json.loads(row["data"] or "{}")
        except (ValueError, TypeError):
            data = {}
        merged = dict(DEFAULT_SETTINGS)
        if isinstance(data, dict):
            merged.update({k: v for k, v in data.items() if k in DEFAULT_SETTINGS})
        return self._coerce(merged)

    def update(self, patch):
        cur = self.get()
        patch = patch if isinstance(patch, dict) else {}
        merged = dict(cur)
        for key in DEFAULT_SETTINGS:
            if key in patch:
                merged[key] = patch[key]
        # policy 是简写：写了 policy 就按档位重置 remote_sensitivity，
        # 除非同一次请求显式给了 remote_sensitivity。
        if "policy" in patch and "remote_sensitivity" not in patch:
            merged["remote_sensitivity"] = list(
                _POLICY_REMOTE.get(str(patch.get("policy")), ["normal"])
            )
        merged = self._coerce(merged)
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                INSERT INTO privacy_settings (user_id, data, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    data = excluded.data, updated_at = excluded.updated_at
                """,
                (self.user_id, json.dumps(merged, ensure_ascii=False), _now_iso()),
            )
            conn.commit()
        return merged

    @staticmethod
    def _coerce(raw):
        out = dict(DEFAULT_SETTINGS)
        out["allow_memory"] = bool(raw.get("allow_memory", True))

        types = raw.get("allowed_memory_types")
        if isinstance(types, (list, tuple)):
            out["allowed_memory_types"] = [t for t in types if t in MEMORY_TYPES]
        else:
            out["allowed_memory_types"] = list(MEMORY_TYPES)

        for key in ("remote_sensitivity", "local_sensitivity"):
            val = raw.get(key)
            if isinstance(val, (list, tuple)):
                out[key] = [s for s in val if s in SENSITIVITIES]
            else:
                out[key] = list(DEFAULT_SETTINGS[key])

        grants = []
        for g in raw.get("temporary_grants") or []:
            if not isinstance(g, dict):
                continue
            scope = str(g.get("scope") or "")
            until = _parse_dt(g.get("until"))
            if scope and until is not None and until >= datetime.now():
                grants.append({"scope": scope, "until": g.get("until")})
        out["temporary_grants"] = grants

        policy = str(raw.get("policy") or "normal")
        out["policy"] = policy if policy in SENSITIVITIES else "normal"
        return out

    # ------------------------------------------------------------------

    def effective(self, *, local: bool):
        """返回出站判定所需的策略视图（含临时授权）。"""
        s = self.get()
        key = "local_sensitivity" if local else "remote_sensitivity"
        allowed = set(s[key])
        prefix = ("local:" if local else "remote:")
        for g in s["temporary_grants"]:
            scope = g.get("scope") or ""
            if scope.startswith(prefix):
                allowed.add(scope[len(prefix):])
        return {
            "allow_memory": s["allow_memory"],
            "memory_types": list(s["allowed_memory_types"]),
            "sensitivity": allowed,
            "policy": s["policy"],
        }
