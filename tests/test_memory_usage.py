# -*- coding: utf-8 -*-
"""A1/A2/A4：记忆"生命周期"与"模型使用权限"分离。

覆盖：
- usage 与 status 独立持久化（重启后仍在）；
- 禁用后 list/get 仍可读、search 检索不到；
- 恢复使用权限不会把 deleted 变回 active；
- HTTP /memory/usage 完整链路，且 /memory/list 仍能看到被禁用的条目。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from siu_memory import MemoryStore  # noqa: E402
import siu_test_support as S  # noqa: E402


class MemoryUsageStoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="siu_usage_")
        self.db = os.path.join(self.dir, "memory.db")
        self.store = MemoryStore(self.db, "u_test")
        self.row = self.store.add("preference", "我的登山杖是碳纤维的，放在阳台柜子里",
                                  sensitivity="normal")
        self.mid = self.row["memory_id"]

    def tearDown(self):
        self.store.close()

    def test_usage_defaults_true_and_participates(self):
        self.assertTrue(self.row["usage_enabled"])
        self.assertTrue(self.row["participates"])

    def test_disable_keeps_lifecycle_and_readable(self):
        row = self.store.set_usage(self.mid, False)
        self.assertFalse(row["usage_enabled"])
        self.assertEqual(row["status"], "active")
        self.assertFalse(row["participates"])
        # 管理面板仍能看到
        listed = self.store.list(status="active")["items"]
        self.assertIn(self.mid, {r["memory_id"] for r in listed})
        self.assertIsNotNone(self.store.get(self.mid))
        # 自动检索拿不到
        hits = self.store.search("登山杖")["items"]
        self.assertNotIn(self.mid, {r["memory_id"] for r in hits})

    def test_usage_persists_across_restart(self):
        self.store.set_usage(self.mid, False)
        self.store.close()
        store2 = MemoryStore(self.db, "u_test")
        try:
            row = store2.get(self.mid)
            self.assertFalse(row["usage_enabled"])
            self.assertEqual(store2.search("登山杖")["items"], [])
        finally:
            store2.close()

    def test_restore_usage_does_not_resurrect_deleted(self):
        self.store.delete(self.mid)
        row = self.store.set_usage(self.mid, True)
        self.assertEqual(row["status"], "deleted")
        self.assertFalse(row["participates"])
        self.assertIsNone(self.store.get(self.mid))
        # 生命周期恢复是另一个动作，且恢复后仍保留 usage 位
        self.store.set_usage(self.mid, False)
        self.assertTrue(self.store.restore(self.mid))
        row = self.store.get(self.mid)
        self.assertEqual(row["status"], "active")
        self.assertFalse(row["usage_enabled"])

    def test_export_import_keeps_usage_flag(self):
        self.store.set_usage(self.mid, False)
        data = self.store.export_all()
        other = MemoryStore(os.path.join(self.dir, "other.db"), "u_test")
        try:
            other.import_all(data)
            row = other.get(self.mid)
            self.assertIsNotNone(row)
            self.assertFalse(row["usage_enabled"])
        finally:
            other.close()


class MemoryUsageApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.appdir = S.make_appdir()
        cls.port = S.free_port()
        cls.mod = S.load_module(cls.appdir, cls.port)
        cls.mod.notify_windows = lambda *a, **k: None
        cls.server = S.LiveServer(cls.mod, cls.port).__enter__()
        cls.user, cls.token = cls.server.register("记忆权限甲", "T-1")

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)

    def _add(self, text):
        code, j = self.server.request("/memory/add", method="POST", token=self.token,
                                      body={"memory_type": "preference", "content": text})
        self.assertEqual(code, 200, j)
        return j["memory"]["memory_id"]

    def test_disable_enable_roundtrip(self):
        mid = self._add("周末固定去塘朗山徒步，装备放在玄关")
        code, j = self.server.request("/memory/usage", method="POST", token=self.token,
                                      body={"memory_id": mid, "enabled": False})
        self.assertEqual(code, 200, j)
        self.assertFalse(j["memory"]["usage_enabled"])
        self.assertEqual(j["memory"]["status"], "active")

        code, j = self.server.request("/memory/search?q=塘朗山", token=self.token)
        self.assertEqual(code, 200, j)
        self.assertNotIn(mid, {i["memory_id"] for i in j["items"]})

        code, j = self.server.request("/memory/list", token=self.token)
        ids = {i["memory_id"] for i in j["items"]}
        self.assertIn(mid, ids)

        code, j = self.server.request("/memory/usage", method="POST", token=self.token,
                                      body={"memory_id": mid, "enabled": True})
        self.assertEqual(code, 200, j)
        code, j = self.server.request("/memory/search?q=塘朗山", token=self.token)
        self.assertIn(mid, {i["memory_id"] for i in j["items"]})

    def test_missing_params(self):
        code, _ = self.server.request("/memory/usage", method="POST", token=self.token,
                                      body={"memory_id": "m_nope", "enabled": True})
        self.assertEqual(code, 404)
        code, _ = self.server.request("/memory/usage", method="POST", token=self.token,
                                      body={"memory_id": "m_x"})
        self.assertEqual(code, 400)


if __name__ == "__main__":
    unittest.main()
