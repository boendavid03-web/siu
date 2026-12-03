# -*- coding: utf-8 -*-
"""B1–B4：画像否认与"禁止该类推断"的持久化语义。

覆盖：
- deny 写 tombstone，投影/推断不能再生成同 (dimension, key)；
- 重启 store 与"换客户端"（新 store 实例）后仍然否认；
- 抑制维度阻止自动推断，但允许用户主动填写；
- HTTP /profile/deny、/profile/suppress，以及 /profile/snapshot 的 denied 分组。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from siu_user_model import UserModelStore  # noqa: E402
import siu_test_support as S  # noqa: E402


class ProfileDenyStoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="siu_deny_")
        self.db = os.path.join(self.dir, "memory.db")
        self.um = UserModelStore(self.db, "u_test")

    def _entry(self, dim="interest_long", key="完全不想被记的兴趣", value="完全不想被记的兴趣"):
        return self.um.upsert(dim, key, value, source="memory", confidence=0.7)

    def test_deny_blocks_reprojection_same_key(self):
        entry = self._entry()
        res = self.um.deny(entry["entry_id"], reason="user")
        self.assertEqual(res["key"], "完全不想被记的兴趣")
        self.assertIn(entry["entry_id"],
                      {e["entry_id"] for e in self.um.snapshot()["denied"]})
        # 同 key、不同 entry_id 的推断不能再生成
        self.assertIsNone(self.um.upsert("interest_long", "完全不想被记的兴趣",
                                         "换个说法重试", source="memory"))
        active = {e["entry_id"] for e in self.um.list()["items"]}
        self.assertNotIn(entry["entry_id"], active)

    def test_deny_persists_across_new_store(self):
        entry = self._entry()
        self.um.deny(entry["entry_id"])
        self.um = None
        um2 = UserModelStore(self.db, "u_test")
        self.assertTrue(um2.is_denied("interest_long", "完全不想被记的兴趣"))
        self.assertIsNone(um2.upsert("interest_long", "完全不想被记的兴趣",
                                     "又一次推断", source="inferred"))

    def test_user_source_can_override_denial(self):
        entry = self._entry()
        self.um.deny(entry["entry_id"])
        new = self.um.upsert("interest_long", "完全不想被记的兴趣",
                             "用户自己改口说确实喜欢", source="user", confirmed=True)
        self.assertIsNotNone(new)
        self.assertFalse(self.um.is_denied("interest_long", "完全不想被记的兴趣"))

    def test_suppress_dimension_blocks_inference_but_not_user(self):
        self.um.suppress("habit", enabled=True, reason="user")
        self.assertIsNone(self.um.upsert("habit", "每天晚上跑步", "每天晚上跑步",
                                         source="inferred"))
        user_row = self.um.upsert("habit", "我确实每天晚上跑步", "我确实每天晚上跑步",
                                  source="user", confirmed=True)
        self.assertIsNotNone(user_row)
        self.assertTrue(self.um.is_suppressed("habit"))
        self.um.suppress("habit", enabled=False)
        self.assertFalse(self.um.is_suppressed("habit"))


class ProfileDenyApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.appdir = S.make_appdir()
        cls.port = S.free_port()
        cls.mod = S.load_module(cls.appdir, cls.port)
        cls.mod.notify_windows = lambda *a, **k: None
        cls.server = S.LiveServer(cls.mod, cls.port).__enter__()
        cls.user, cls.token = cls.server.register("画像否认甲", "T-1")

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)

    def test_deny_via_http_survives_projection(self):
        _, j = self.server.request("/memory/add", method="POST", token=self.token,
                                   body={"memory_type": "preference",
                                         "content": "我特别喜欢凌晨三点打游戏，这是固定习惯"})
        mid = j["memory"]["memory_id"]

        code, snap = self.server.request("/profile/snapshot", token=self.token)
        self.assertEqual(code, 200)
        entries = [e for items in snap["dimensions"].values() for e in items]
        target = next(e for e in entries if mid in (e.get("memory_ids") or []))
        code, denied = self.server.request("/profile/deny", method="POST", token=self.token,
                                           body={"entry_id": target["entry_id"],
                                                 "reason": "这条推断不对"})
        self.assertEqual(code, 200, denied)
        self.assertEqual(denied["denied"]["key"], "我特别喜欢凌晨三点打游戏，这是固定习惯"[:24])

        # 再次 snapshot 会触发投影；被否认的 key 不得复活
        _, snap2 = self.server.request("/profile/snapshot", token=self.token)
        active = [e for items in snap2["dimensions"].values() for e in items]
        self.assertFalse(any(e["key"] == denied["denied"]["key"] for e in active))
        self.assertTrue(any(d["key"] == denied["denied"]["key"] for d in snap2["denials"]))

    def test_suppress_via_http(self):
        code, j = self.server.request("/profile/suppress", method="POST", token=self.token,
                                      body={"dimension": "idea", "enabled": True,
                                            "reason": "不想被猜想法"})
        self.assertEqual(code, 200, j)
        _, j = self.server.request("/profile/suppressed", token=self.token)
        self.assertIn("idea", {i["dimension"] for i in j["items"]})
        code, j = self.server.request("/profile/suppress", method="POST", token=self.token,
                                      body={"dimension": "not_a_dim"})
        self.assertEqual(code, 400)


if __name__ == "__main__":
    unittest.main()
