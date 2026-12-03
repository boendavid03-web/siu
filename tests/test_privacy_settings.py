# -*- coding: utf-8 -*-
"""E1：隐私策略后端持久化 + /health runtime.scope。

覆盖：
- 默认值（远程只发 normal）；
- allow_memory / allowed_memory_types / policy 更新与持久化；
- 临时授权到期语义；
- HTTP GET/POST /privacy/settings，重启代理后仍有效；
- /health 的 runtime 字段。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from siu_privacy_settings import PrivacySettingsStore  # noqa: E402
import siu_test_support as S  # noqa: E402


class PrivacySettingsStoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="siu_priv_")
        self.db = os.path.join(self.dir, "memory.db")
        self.store = PrivacySettingsStore(self.db, "u_test")

    def test_defaults_are_conservative_for_remote(self):
        s = self.store.get()
        self.assertTrue(s["allow_memory"])
        self.assertEqual(s["remote_sensitivity"], ["normal"])
        eff = self.store.effective(local=False)
        self.assertEqual(eff["sensitivity"], {"normal"})
        self.assertIn("sensitive", self.store.effective(local=True)["sensitivity"])

    def test_update_persists_and_normalizes(self):
        self.store.update({"allow_memory": False,
                           "allowed_memory_types": ["preference", "bogus"],
                           "remote_sensitivity": ["normal", "private", "nope"]})
        s = self.store.get()
        self.assertFalse(s["allow_memory"])
        self.assertEqual(s["allowed_memory_types"], ["preference"])
        self.assertEqual(s["remote_sensitivity"], ["normal", "private"])
        # 新实例 = 重启/换客户端
        other = PrivacySettingsStore(self.db, "u_test")
        self.assertFalse(other.get()["allow_memory"])

    def test_empty_memory_types_means_none_not_all(self):
        self.store.update({"allowed_memory_types": []})
        self.assertEqual(self.store.effective(local=True)["memory_types"], [])

    def test_policy_shorthand(self):
        s = self.store.update({"policy": "private"})
        self.assertEqual(s["policy"], "private")
        self.assertEqual(s["remote_sensitivity"], ["normal"])

    def test_temporary_grant(self):
        until = (datetime.now() + timedelta(hours=1)).replace(microsecond=0).isoformat()
        self.store.update({"temporary_grants": [{"scope": "remote:private", "until": until}]})
        self.assertIn("private", self.store.effective(local=False)["sensitivity"])
        past = (datetime.now() - timedelta(hours=1)).replace(microsecond=0).isoformat()
        self.store.update({"temporary_grants": [{"scope": "remote:sensitive", "until": past}]})
        self.assertNotIn("sensitive", self.store.effective(local=False)["sensitivity"])


class PrivacyApiTest(unittest.TestCase):
    def setUp(self):
        self.appdir = S.make_appdir()
        self.port = S.free_port()
        self.mod = S.load_module(self.appdir, self.port)
        self.mod.notify_windows = lambda *a, **k: None
        self.server = S.LiveServer(self.mod, self.port).__enter__()
        self.user, self.token = self.server.register("隐私甲", "T-1")

    def tearDown(self):
        self.server.__exit__(None, None, None)

    def test_roundtrip_and_restart(self):
        code, j = self.server.request("/privacy/settings", token=self.token)
        self.assertEqual(code, 200, j)
        self.assertTrue(j["settings"]["allow_memory"])
        code, j = self.server.request("/privacy/settings", method="POST", token=self.token,
                                      body={"allow_memory": False,
                                            "allowed_memory_types": ["goal"]})
        self.assertEqual(code, 200, j)
        self.assertFalse(j["settings"]["allow_memory"])

        # 同一 appdir 重新加载模块 = 后端重启
        port2 = S.free_port()
        mod2 = S.load_module(self.appdir, port2)
        mod2.notify_windows = lambda *a, **k: None
        srv2 = S.LiveServer(mod2, port2).__enter__()
        try:
            # 复用同一份 auth 文件里的 token 需要重新登录，直接读 store 更稳
            from siu_privacy_settings import PrivacySettingsStore
            store = PrivacySettingsStore(
                os.path.join(self.appdir, "user_memory", self.user["id"], "memory.db"),
                self.user["id"])
            self.assertFalse(store.get()["allow_memory"])
        finally:
            srv2.__exit__(None, None, None)

    def test_health_runtime(self):
        code, j = self.server.request("/health", token=self.token)
        self.assertEqual(code, 200, j)
        self.assertIn("runtime", j)
        self.assertIn(j["runtime"]["scope"], ("local", "remote", "unknown"))
        self.assertIn("policy", j["runtime"])


if __name__ == "__main__":
    unittest.main()
