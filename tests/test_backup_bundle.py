# -*- coding: utf-8 -*-
"""T20：整机备份/恢复必须包含新增权限、否认、静音与隐私策略状态。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import siu_test_support as S  # noqa: E402


class BackupBundleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.appdir = S.make_appdir()
        cls.port = S.free_port()
        cls.mod = S.load_module(cls.appdir, cls.port)
        cls.mod.notify_windows = lambda *a, **k: None
        cls.server = S.LiveServer(cls.mod, cls.port).__enter__()
        cls.u1, cls.t1 = cls.server.register("备份甲", "T-1")
        cls.u2, cls.t2 = cls.server.register("备份乙", "T-2")

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)

    def test_bundle_roundtrip_includes_new_state(self):
        s, t = self.server, self.t1
        _, j = s.request("/memory/add", method="POST", token=t,
                         body={"memory_type": "preference",
                               "content": "备份用记忆：凌晨写代码时喝无糖可乐"})
        mid = j["memory"]["memory_id"]

        _, snap = s.request("/profile/snapshot", token=t)
        entries = [e for items in snap["dimensions"].values() for e in items]
        target = next(e for e in entries if mid in (e.get("memory_ids") or []))
        s.request("/memory/usage", method="POST", token=t,
                  body={"memory_id": mid, "enabled": False})
        s.request("/profile/deny", method="POST", token=t,
                  body={"entry_id": target["entry_id"], "reason": "测试"})
        s.request("/profile/suppress", method="POST", token=t,
                  body={"dimension": "habit", "enabled": True})
        s.request("/proactive/mute", method="POST", token=t,
                  body={"topic": "habit", "permanent": True})
        s.request("/privacy/settings", method="POST", token=t,
                  body={"allow_memory": False, "allowed_memory_types": ["goal"]})

        code, j = s.request("/export/bundle", token=t)
        self.assertEqual(code, 200, j)
        bundle = j["bundle"]
        self.assertEqual(bundle["schema_version"], 2)
        mem = next(m for m in bundle["memories"]["memories"] if m["memory_id"] == mid)
        self.assertFalse(mem["usage_enabled"])
        self.assertTrue(bundle["profile"]["denials"])
        self.assertTrue(any(x["dimension"] == "habit"
                            for x in bundle["profile"]["suppressions"]))
        self.assertTrue(any(m["topic"] == "habit" and m["until_at"] is None
                            for m in bundle["proactive"]["mutes"]))
        self.assertFalse(bundle["privacy"]["settings"]["allow_memory"])

        # 恢复到另一个账号
        code, j = s.request("/import/bundle", method="POST", token=self.t2,
                            body={"bundle": bundle})
        self.assertEqual(code, 200, j)
        self.assertEqual(j["memories"]["added"], 1)

        _, j2 = s.request("/memory/list", token=self.t2)
        restored = next(x for x in j2["items"] if x["memory_id"] == mid)
        self.assertFalse(restored["usage_enabled"])
        _, j3 = s.request("/profile/suppressed", token=self.t2)
        self.assertIn("habit", {x["dimension"] for x in j3["items"]})
        self.assertTrue(any(d["key"] for d in j3["denied"]))
        _, j4 = s.request("/proactive/queue", token=self.t2)
        self.assertTrue(any(m["topic"] == "habit" and m["until_at"] is None
                            for m in j4["muted"]))
        _, j5 = s.request("/privacy/settings", token=self.t2)
        self.assertFalse(j5["settings"]["allow_memory"])

        # 重复导入幂等
        code, j = s.request("/import/bundle", method="POST", token=self.t2,
                            body={"bundle": bundle})
        self.assertEqual(code, 200, j)
        self.assertEqual(j["memories"]["added"], 0)


if __name__ == "__main__":
    unittest.main()
