# -*- coding: utf-8 -*-
"""Phase 2/3 接口端到端验收（画像 / AI 眼中的我 / 主动提问）。

覆盖：
1. /profile/snapshot 结构、未确认条目不进 confirmed 视图
2. confirm → correct → history 留痕 → delete
3. /profile/gaps、/profile/timeline
4. /proactive/settings 读写、队列结构
5. /proactive/answer 写入记忆并更新画像
6. 账号隔离 & 未登录 401
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import siu_test_support as S  # noqa: E402


class ProfileProactiveApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.appdir = S.make_appdir()
        cls.port = S.free_port()
        cls.mod = S.load_module(cls.appdir, cls.port)
        cls.mod.notify_windows = lambda *a, **k: None
        cls.server = S.LiveServer(cls.mod, cls.port).__enter__()
        cls.u1, cls.t1 = cls.server.register("画像甲", "T-1")
        cls.u2, cls.t2 = cls.server.register("画像乙", "T-2")

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)

    def test_auth_required(self):
        for path in ("/profile/snapshot", "/profile/gaps", "/proactive/queue"):
            code, _ = self.server.request(path)
            self.assertEqual(code, 401, path)

    def test_profile_chain(self):
        um = self.mod._user_model_store(self.u1["id"])
        e = um.upsert("goal_long", "phd", "28Fall 申请美国 CS/具身智能全奖 PhD",
                      source="inferred", confidence=0.5, confirmed=False)
        eid = e["entry_id"] if "entry_id" in e else e.get("id")

        code, j = self.server.request("/profile/snapshot", token=self.t1)
        self.assertEqual(code, 200, j)
        self.assertIn("dimensions", j)
        dims = j.get("confirmed_dimensions") or {}
        self.assertFalse(any(item.get("entry_id") == eid for items in dims.values() for item in items),
                         "未确认条目不应出现在已确认视图")

        code, j = self.server.request("/profile/confirm", method="POST", token=self.t1, body={"entry_id": eid})
        self.assertEqual(code, 200, j)
        self.assertTrue(j["entry"]["confirmed"])

        code, j = self.server.request("/profile/correct", method="POST", token=self.t1,
                                      body={"entry_id": eid, "value": "目标是 28Fall 美国 CS 全奖 PhD（已确认）"})
        self.assertEqual(code, 200, j)
        self.assertIn("已确认", j["entry"]["value"])

        code, j = self.server.request("/profile/history?entry_id=" + eid, token=self.t1)
        self.assertTrue(len(j["items"]) >= 1)

        code, j = self.server.request("/profile/gaps", token=self.t1)
        self.assertEqual(code, 200)
        self.assertIsInstance(j["items"], list)

        code, j = self.server.request("/profile/timeline?days=30", token=self.t1)
        self.assertEqual(code, 200)
        self.assertIsInstance(j["items"], list)

        code, j = self.server.request("/profile/delete", method="POST", token=self.t1,
                                      body={"entry_id": eid})
        self.assertTrue(j["ok"])

    def test_proactive_settings_and_answer(self):
        code, j = self.server.request("/proactive/settings", token=self.t1)
        self.assertEqual(code, 200, j)
        self.assertIn("enabled", j["settings"])

        code, j = self.server.request("/proactive/settings", method="POST", token=self.t1,
                                      body={"enabled": True, "max_per_day": 2,
                                            "quiet_start": "23:00", "quiet_end": "07:00"})
        self.assertEqual(code, 200, j)
        self.assertEqual(j["settings"]["max_per_day"], 2)

        code, j = self.server.request("/proactive/queue", token=self.t1)
        self.assertEqual(code, 200)
        for key in ("pending", "answered", "skipped", "muted"):
            self.assertIn(key, j)

        pe = self.mod._proactive_engine(self.u1["id"])
        cands = pe.generate_candidates()
        self.assertTrue(cands, "空白画像应能生成候选问题")
        cand = cands[0]
        self.assertIn("question", cand)
        self.assertIn("score_parts", cand)

        code, j = self.server.request("/proactive/answer", method="POST", token=self.t1,
                                      body={"qid": cand["id"], "answer": "这是当前的长期方向，不是临时任务"})
        self.assertEqual(code, 200, j)
        self.assertTrue(j["saved_memory_ids"] or j["profile_updates"],
                        "回答后应写入记忆或更新画像：%s" % j)

        code, j = self.server.request("/proactive/skip", method="POST", token=self.t1, body={"qid": "no-such"})
        self.assertEqual(code, 404, j)

        code, j = self.server.request("/proactive/mute", method="POST", token=self.t1,
                                      body={"topic": "兴趣发现", "days": 7})
        self.assertTrue(j["ok"])

    def test_isolation(self):
        pe2 = self.mod._proactive_engine(self.u2["id"])
        answered2 = pe2.queue().get("answered") or []
        self.assertEqual(len(answered2), 0, "乙的队列不应包含甲的回答")


if __name__ == "__main__":
    unittest.main(verbosity=2)
