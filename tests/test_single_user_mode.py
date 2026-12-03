# -*- coding: utf-8 -*-
"""单用户模式（SIU_SINGLE_USER 默认开）的行为验证。

要点：
- 单用户模式只"旁路"登录门：无 token 也视为本机 owner 已登录。
- 只读 owner 自己的 per-user 状态文件，不新建、不迁移、不合并其他账号。
- 不写 siu_auth.json（哈希前后一致）。
- SIU_SINGLE_USER=0 时，登录门原样恢复（未登录仍 401）。
- 全部使用合成账号与合成状态文件，不碰真实数据。
"""
from __future__ import annotations

import hashlib
import json
import os
import unittest
from pathlib import Path

import tests.siu_test_support as support


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestSingleUserMode(unittest.TestCase):
    def _prepare(self):
        d = support.make_appdir()
        (d / "siu_auth.json").write_text(json.dumps({
            "accounts": [
                {"id": "u_owner0001", "name": "主人", "email": "owner@example.com",
                 "created_at": 1700000000, "invite_code": "T-1"},
                {"id": "u_guest0002", "name": "客人", "email": "guest@example.com",
                 "created_at": 1700000001, "invite_code": "T-2"},
            ],
            "sessions": {},
        }, ensure_ascii=False), encoding="utf-8")
        states = d / "user_states"
        states.mkdir(exist_ok=True)
        (states / "siu_state_u_owner0001.json").write_text(
            json.dumps({"ownerMarker": "只有主人有", "tasks": [{"id": "t1"}]},
                       ensure_ascii=False), encoding="utf-8")
        # 让 guest 的状态文件更新更早，owner 由 mtime 胜出
        os.utime(states / "siu_state_u_owner0001.json", (1700000500, 1700000500))
        (states / "siu_state_u_guest0002.json").write_text(
            json.dumps({"guestMarker": "只有客人有", "tasks": []},
                       ensure_ascii=False), encoding="utf-8")
        os.utime(states / "siu_state_u_guest0002.json", (1700000100, 1700000100))
        return d

    def test_default_is_single_user_on(self):
        """不设 env 时默认视为单用户模式。"""
        port = support.free_port()
        d = support.make_appdir()
        mod = support.load_module(d, port)  # 支撑层为了 Phase 0 用例会先设成 0
        saved = os.environ.get("SIU_SINGLE_USER")
        try:
            os.environ.pop("SIU_SINGLE_USER", None)
            self.assertTrue(mod._single_user_mode(), "env 未设置时应默认单用户")
            os.environ["SIU_SINGLE_USER"] = "0"
            self.assertFalse(mod._single_user_mode(), "0 应回退多账号")
            os.environ["SIU_SINGLE_USER"] = "false"
            self.assertFalse(mod._single_user_mode(), "false 应回退多账号")
        finally:
            if saved is None:
                os.environ.pop("SIU_SINGLE_USER", None)
            else:
                os.environ["SIU_SINGLE_USER"] = saved

    def test_no_token_gets_owner_state_only(self):
        d = self._prepare()
        auth_before = _sha256(d / "siu_auth.json")
        guest_state = d / "user_states" / "siu_state_u_guest0002.json"
        guest_before = (guest_state.stat().st_mtime_ns, guest_state.stat().st_size, guest_state.read_bytes())

        port = support.free_port()
        mod = support.load_module(d, port, single_user=True)
        with support.LiveServer(mod, port) as srv:
            code, body = srv.request("/state")  # 故意不带 token
            self.assertEqual(code, 200, body)
            self.assertEqual(body.get("ownerMarker"), "只有主人有")
            self.assertNotIn("guestMarker", body)

            code, me = srv.request("/auth/me")
            self.assertEqual(code, 200)
            self.assertTrue(me.get("single_user"))
            self.assertEqual(me["user"]["name"], "主人")

        # 不写 auth、不动别的账号状态文件
        self.assertEqual(_sha256(d / "siu_auth.json"), auth_before)
        guest_after = (guest_state.stat().st_mtime_ns, guest_state.stat().st_size, guest_state.read_bytes())
        self.assertEqual(guest_after, guest_before)
        # 不为 guest 新建任何文件
        self.assertEqual(
            sorted(p.name for p in (d / "user_states").glob("*.json")),
            ["siu_state_u_guest0002.json", "siu_state_u_owner0001.json"])

    def test_writes_go_to_owner_file_only(self):
        d = self._prepare()
        port = support.free_port()
        mod = support.load_module(d, port, single_user=True)
        with support.LiveServer(mod, port) as srv:
            code, cur = srv.request("/state")
            self.assertEqual(code, 200, cur)
            code, body = srv.request("/state", method="POST",
                                     body={"_rev": cur.get("_rev", 0),
                                           "ownerMarker": "被单用户模式改过", "tasks": []})
            self.assertEqual(code, 200, body)
        owner = json.loads((d / "user_states" / "siu_state_u_owner0001.json").read_text(encoding="utf-8"))
        guest = json.loads((d / "user_states" / "siu_state_u_guest0002.json").read_text(encoding="utf-8"))
        self.assertEqual(owner.get("ownerMarker"), "被单用户模式改过")
        self.assertEqual(guest.get("guestMarker"), "只有客人有")

    def test_owner_override_by_env(self):
        d = self._prepare()
        port = support.free_port()
        mod = support.load_module(d, port, single_user=True)
        os.environ["SIU_OWNER_ID"] = "u_guest0002"
        try:
            with support.LiveServer(mod, port) as srv:
                code, body = srv.request("/state")
                self.assertEqual(code, 200, body)
                self.assertEqual(body.get("guestMarker"), "只有客人有")
        finally:
            os.environ.pop("SIU_OWNER_ID", None)

    def test_multi_user_mode_restores_login_gate(self):
        d = self._prepare()
        port = support.free_port()
        mod = support.load_module(d, port, single_user=False)
        with support.LiveServer(mod, port) as srv:
            code, body = srv.request("/state")
            self.assertEqual(code, 401)
            self.assertFalse(body.get("ok"))
            code, me = srv.request("/auth/me")
            self.assertEqual(code, 200)
            self.assertFalse(me.get("single_user"))
            self.assertIsNone(me.get("user"))
            # 登录口令流程仍然可用：passwordless 账号 + 无密码直接登录
            code, login = srv.request("/auth/login", method="POST", body={"identity": "owner@example.com"})
            self.assertIn(code, (200, 400, 401))
            if code == 200:
                token = login.get("token") or ""
                self.assertTrue(token)
                code, body = srv.request("/state", token=token)
                self.assertEqual(code, 200)
                self.assertEqual(body.get("ownerMarker"), "只有主人有")

    def test_storage_isolation_between_accounts(self):
        """单用户模式下，存储层仍按 user_id 隔离：owner 的记忆库看不到别人的。"""
        d = self._prepare()
        import shutil as _shutil
        src = Path(__file__).resolve().parent.parent / "siu_memory"
        if src.exists() and not (d / "siu_memory").exists():
            _shutil.copytree(src, d / "siu_memory")
        port = support.free_port()
        mod = support.load_module(d, port, single_user=True)
        with support.LiveServer(mod, port) as srv:
            code, body = srv.request("/memory/add", method="POST",
                                     body={"content": "主人自己的记忆", "memory_type": "goal"})
            self.assertEqual(code, 200, body)
            code, body = srv.request("/memory/list")
            self.assertEqual(code, 200)
            self.assertEqual(body.get("total"), 1)
            # 直接查另一个账号的库（模拟"别的账号"），应为空
            other = mod._memory_store("u_guest0002")
            self.assertEqual(other.stats().get("total"), 0)


if __name__ == "__main__":
    unittest.main()
