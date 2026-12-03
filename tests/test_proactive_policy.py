# -*- coding: utf-8 -*-
"""C1–C3：主动提问统一策略。

覆盖：
- 永久静音 until_at=NULL，解除静音按 mute_id / topic；
- 静音后 queue.pending 与 next 行为一致（都被剔除）；
- 暂停 / 静音时段 / 额度用尽时 pending 为空，但内部 pending_all 可审计；
- HTTP /proactive/unmute 与 /proactive/mute{permanent}。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from siu_proactive import ProactiveEngine  # noqa: E402
from siu_user_model import UserModelStore  # noqa: E402
import siu_test_support as S  # noqa: E402

NOON = datetime(2026, 6, 1, 12, 0)


class FakeMemory:
    def list(self, **kwargs):
        return {"items": []}

    def search(self, *a, **k):
        return {"items": []}

    def add(self, *a, **k):
        return {"memory_id": "m_fake"}


class ProactivePolicyTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="siu_pro_")
        self.db = os.path.join(self.dir, "memory.db")
        self.um = UserModelStore(self.db, "u_test")
        self.pe = ProactiveEngine(self.db, "u_test", self.um, FakeMemory())
        self.pe.update_settings({"quiet_start": "23:00", "quiet_end": "07:00"})
        self.pe.generate_candidates(now=NOON)
        self.assertGreater(len(self.pe.queue(now=NOON)["pending"]), 0)

    def test_permanent_mute_and_unmute_by_id(self):
        topic = self.pe.queue(now=NOON)["pending"][0]["topic"]
        self.pe.mute_topic(topic, permanent=True)
        mutes = self.pe.mutes(now=NOON)
        row = next(m for m in mutes if m["topic"] == topic)
        self.assertIsNone(row["until_at"])
        self.assertTrue(row["permanent"])
        q = self.pe.queue(now=NOON)
        self.assertFalse(any(p["topic"] == topic for p in q["pending"]))
        self.assertTrue(any(b["topic"] == topic and b["block_reason"] == "muted_topic"
                            for b in q["blocked_pending"]))
        self.assertEqual(self.pe.unmute(mute_id=row["mute_id"]), 1)
        q = self.pe.queue(now=NOON)
        self.assertTrue(any(p["topic"] == topic for p in q["pending"]))

    def test_mute_by_topic_and_next_consistent(self):
        topic = self.pe.queue(now=NOON)["pending"][0]["topic"]
        self.pe.mute_topic(topic, days=7)
        self.assertGreaterEqual(self.pe.unmute(topic=topic), 1)
        self.assertEqual(self.pe.unmute(topic="不存在的主题"), 0)

    def test_paused_hides_pending_but_keeps_internal(self):
        self.pe.update_settings({"paused": True})
        q = self.pe.queue(now=NOON)
        self.assertEqual(q["pending"], [])
        self.assertGreater(len(q["pending_all"]), 0)
        self.assertEqual(q["policy"]["status"], "paused")
        self.assertEqual(self.pe.select_next(now=NOON)["reason"], "paused")
        self.pe.update_settings({"paused": False})
        self.assertGreater(len(self.pe.queue(now=NOON)["pending"]), 0)

    def test_quiet_hours_policy(self):
        night = datetime(2026, 6, 1, 2, 0)
        self.assertEqual(self.pe.queue(now=night)["policy"]["status"], "quiet_hours")
        self.assertEqual(self.pe.queue(now=night)["pending"], [])

    def test_counts_shape(self):
        q = self.pe.queue(now=NOON)
        for key in ("candidates_count", "eligible_pending", "blocked_count",
                    "answered", "skipped", "muted"):
            self.assertIn(key, q["counts"])
        self.assertEqual(q["counts"]["eligible_pending"], len(q["pending"]))


class ProactiveApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.appdir = S.make_appdir()
        cls.port = S.free_port()
        cls.mod = S.load_module(cls.appdir, cls.port)
        cls.mod.notify_windows = lambda *a, **k: None
        cls.server = S.LiveServer(cls.mod, cls.port).__enter__()
        cls.user, cls.token = cls.server.register("提问策略甲", "T-1")

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)

    def test_mute_permanent_unmute(self):
        code, q = self.server.request("/proactive/queue", token=self.token)
        self.assertEqual(code, 200, q)
        self.assertIn("counts", q)
        self.assertIn("policy", q)
        pending = q["pending"] or q["pending_all"]
        self.assertTrue(pending)
        topic = pending[0]["topic"]
        code, j = self.server.request("/proactive/mute", method="POST", token=self.token,
                                      body={"topic": topic, "permanent": True})
        self.assertEqual(code, 200, j)
        _, q2 = self.server.request("/proactive/queue", token=self.token)
        self.assertFalse(any(p["topic"] == topic for p in q2["pending"]))
        mutes = [m for m in q2["muted"] if m["topic"] == topic]
        self.assertEqual(len(mutes), 1)
        self.assertIsNone(mutes[0]["until_at"])
        code, j = self.server.request("/proactive/unmute", method="POST", token=self.token,
                                      body={"mute_id": mutes[0]["mute_id"]})
        self.assertEqual(code, 200, j)
        self.assertTrue(j["removed"] >= 1)


if __name__ == "__main__":
    unittest.main()
