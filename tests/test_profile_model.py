# -*- coding: utf-8 -*-
"""UserModelStore 单元测试（契约 §2）。

运行（项目根目录）::

    C:\\Users\\DBY\\AppData\\Local\\Programs\\Python\\Python310\\python.exe \
        -m unittest tests.test_profile_model -v
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from siu_user_model import UserModelStore, DIMENSIONS  # noqa: E402


class _TmpDB:
    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="siu_um_test_")
        self.path = os.path.join(self.dir, "profile_test.db")


class TestUserModelStore(unittest.TestCase):
    def setUp(self):
        self.tmp = _TmpDB()

    # -- 1. upsert -> confirm -> correct -> history 完整链路 -----------------

    def test_upsert_confirm_correct_history_chain(self):
        um = UserModelStore(self.tmp.path, "user_a")
        entry = um.upsert(
            "interest_short", "topic", "世界模型",
            source="inferred", confidence=0.5, confirmed=False,
        )
        self.assertEqual(entry["value"], "世界模型")
        self.assertFalse(entry["confirmed"])
        self.assertEqual(entry["source"], "inferred")
        eid = entry["entry_id"]

        confirmed = um.confirm(eid)
        self.assertTrue(confirmed["confirmed"])

        corrected = um.correct(eid, "世界模型与 VLA")
        self.assertEqual(corrected["value"], "世界模型与 VLA")
        self.assertTrue(corrected["confirmed"])
        self.assertEqual(corrected["source"], "user")

        history = um.history(eid)
        # upsert（首条创建不写旧值快照）-> confirm -> correct，至少两条历史
        self.assertGreaterEqual(len(history), 2)
        actions = [h["action"] for h in history]
        self.assertIn("confirm", actions)
        self.assertIn("correct", actions)
        # correct 后旧值必须留在 history 里
        correct_records = [h for h in history if h["action"] == "correct"]
        self.assertTrue(correct_records)
        self.assertEqual(correct_records[-1]["old_value"], "世界模型")
        snapshot = correct_records[-1]["snapshot"]
        self.assertEqual(snapshot["value"], "世界模型")
        self.assertEqual(snapshot["source"], "inferred")

    # -- 2. 未确认条目不进 snapshot 的“已确认”视图 --------------------------

    def test_unconfirmed_not_in_confirmed_view(self):
        um = UserModelStore(self.tmp.path, "user_a")
        um.upsert("skill", "lang", "Python", source="inferred", confirmed=False)

        snap = um.snapshot()
        self.assertIn("skill", snap["dimensions"])
        self.assertNotIn("skill", snap["confirmed_dimensions"])

        entry = um.list("skill")["items"][0]
        um.confirm(entry["entry_id"])
        snap2 = um.snapshot()
        self.assertIn("skill", snap2["confirmed_dimensions"])

    # -- 3. gaps / stale / timeline 三个时间维度查询 -------------------------

    def test_gaps_reflect_missing_dimensions(self):
        um = UserModelStore(self.tmp.path, "user_a")
        gaps = um.gaps()
        gap_dims = {g["dimension"] for g in gaps}
        self.assertEqual(gap_dims, set(DIMENSIONS))

        um.upsert("basic", "name", "博元", source="user", confirmed=True)
        gaps2 = um.gaps()
        gap_dims2 = {g["dimension"] for g in gaps2}
        self.assertNotIn("basic", gap_dims2)
        self.assertIn("role", gap_dims2)

    def test_stale_detects_outdated_entries(self):
        um = UserModelStore(self.tmp.path, "user_a")
        um.upsert("habit", "sleep", "熬夜", source="inferred")
        now_far = datetime(2026, 12, 3) + timedelta(days=120)
        stale = um.stale(days=30, now=now_far)
        self.assertEqual(len(stale), 1)
        self.assertIn("outdated", stale[0]["stale_reasons"])

        # 当天数据不算过期
        fresh = um.stale(days=30, now=datetime(2026, 12, 3))
        self.assertEqual(fresh, [])

    def test_timeline_recent_window(self):
        um = UserModelStore(self.tmp.path, "user_a")
        um.upsert("project", "proj", "SIU 2.0", source="inferred")
        now = datetime(2026, 12, 3)
        recent = um.timeline(days=30, now=now)
        self.assertEqual(len(recent), 1)
        self.assertLessEqual(recent[0]["days_ago"], 30)

        old_now = datetime(2026, 12, 3) + timedelta(days=60)
        older_window = um.timeline(days=30, now=old_now)
        self.assertEqual(older_window, [])

    # -- 4. 6 问：数据不足时 insufficient_data=true，禁止编造 ----------------

    def test_history_questions_insufficient_when_empty(self):
        um = UserModelStore(self.tmp.path, "user_a")
        answers = um.answers_to_history_questions(now=datetime(2026, 12, 3))
        self.assertEqual(set(answers.keys()), {
            "recent_focus", "interest_change", "unfinished_goals",
            "valuable_ideas", "recent_life_focus", "abandoned_plans",
        })
        for ans in answers.values():
            self.assertTrue(ans["insufficient_data"])
            self.assertEqual(ans["items"], [])
            self.assertEqual(ans["summary"], "")

    def test_history_questions_filled_from_stored_entries(self):
        um = UserModelStore(self.tmp.path, "user_a")
        now = datetime(2026, 12, 3)
        um.upsert("interest_short", "topic", "世界模型", source="inferred")
        um.upsert("idea", "idea_1", "把记忆分层注入 system prompt", source="inferred",
                  confidence=0.8)
        um.upsert("project", "proj", "SIU 2.0", source="inferred")

        answers = um.answers_to_history_questions(now=now)
        self.assertFalse(answers["recent_focus"]["insufficient_data"])
        self.assertTrue(any(i["value"] == "世界模型" for i in answers["recent_focus"]["items"]))
        self.assertFalse(answers["valuable_ideas"]["insufficient_data"])
        self.assertFalse(answers["recent_life_focus"]["insufficient_data"])

        # 放弃的计划：软删除一条目标后应进入 abandoned_plans
        g = um.upsert("goal_short", "plan", "学完 Rust", source="inferred")
        um.delete(g["entry_id"], reason="主动放弃")
        answers2 = um.answers_to_history_questions(now=now)
        self.assertFalse(answers2["abandoned_plans"]["insufficient_data"])

    # -- 5. 账号隔离：两个 user_id 同库互不可见 -----------------------------

    def test_account_isolation(self):
        um_a = UserModelStore(self.tmp.path, "user_a")
        um_b = UserModelStore(self.tmp.path, "user_b")
        um_a.upsert("basic", "name", "A 的名字", source="user")
        um_a.confirm(um_a.list("basic")["items"][0]["entry_id"])

        self.assertEqual(um_b.list()["items"], [])
        self.assertEqual(um_b.snapshot()["dimensions"], {})
        self.assertEqual(um_b.history(), [])
        self.assertEqual(um_b.gaps().__len__(), len(DIMENSIONS))

        # A 的历史里有记录，B 查不到
        self.assertEqual(len(um_a.history()), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
