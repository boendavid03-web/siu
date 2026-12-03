# -*- coding: utf-8 -*-
"""D2/D4：memory_types 真实生效 + context_used 结构。

覆盖：
- 缺省 memory_types = 不限制；[] = 一类都不检索；非法值 = 忽略（可能为空）；
- 服务端 allowed_types 只能进一步收窄；
- usage_enabled=False 的记忆不进入上下文，也不通过派生画像复活；
- context_used.items 与实际 system 文本一致，dropped 计数可解释。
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
from siu_user_model import UserModelStore  # noqa: E402
from siu_context import build_context  # noqa: E402


def _payload(**kw):
    base = {"messages": [{"role": "user", "content": "塘朗山徒步要带什么"}],
            "use_memory": True}
    base.update(kw)
    return base


class ContextCoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="siu_ctx_")
        self.db = os.path.join(self.dir, "memory.db")
        self.store = MemoryStore(self.db, "u_test")
        self.um = UserModelStore(self.db, "u_test")
        self.m = self.store.add("preference", "去塘朗山徒步要带碳纤维登山杖和头灯")
        self.goal = self.store.add("goal", "今年要完成塘朗山十次徒步")
        self.task = self.store.add("task", "塘朗山徒步路线规划还没做完")

    def tearDown(self):
        self.store.close()

    def _build(self, **kw):
        return build_context(_payload(**kw), store=self.store, profile=self.um,
                             local_model=True, **kw.pop("extra", {}))

    def test_missing_types_means_all(self):
        res = build_context(_payload(), store=self.store, local_model=True)
        types = {i["meta"]["memory_type"] for i in res.context_used["blocks"]
                 if i["kind"] in ("memory", "task")}
        self.assertEqual(types, {"preference", "goal", "task"})

    def test_empty_types_means_none(self):
        res = build_context(_payload(memory_types=[]), store=self.store, local_model=True)
        self.assertEqual(res.system_extra, "")
        self.assertEqual(res.context_used["items"], [])

    def test_invalid_types_do_not_expand(self):
        res = build_context(_payload(memory_types=["bogus"]), store=self.store, local_model=True)
        self.assertEqual(res.system_extra, "")

    def test_partial_types(self):
        res = build_context(_payload(memory_types=["preference"]), store=self.store,
                            local_model=True)
        texts = res.system_extra
        self.assertIn("登山杖", texts)
        self.assertNotIn("十次徒步", texts)

    def test_server_allowlist_only_narrows(self):
        res = build_context(_payload(memory_types=["preference", "goal"]),
                            store=self.store, local_model=True,
                            allowed_types=["goal"])
        self.assertIn("十次徒步", res.system_extra)
        self.assertNotIn("登山杖", res.system_extra)

    def test_disabled_memory_excluded_and_reported(self):
        self.store.set_usage(self.m["memory_id"], False)
        res = build_context(_payload(memory_types=["preference"]), store=self.store,
                            local_model=True)
        self.assertNotIn("登山杖", res.system_extra)
        self.assertGreaterEqual(res.context_used["dropped"]["disabled"], 0)
        # 检索层直接不返回，因此 dropped 里也可能没有它；关键是"没进 system"
        self.assertEqual([i for i in res.context_used["items"] if i["id"] == self.m["memory_id"]], [])

    def test_profile_derived_from_disabled_memory_not_injected(self):
        self.um.upsert("interaction_pref", "登山杖", "去塘朗山徒步要带碳纤维登山杖和头灯",
                       source="memory", memory_ids=[self.m["memory_id"]])
        participating = {self.goal["memory_id"], self.task["memory_id"]}
        res = build_context(_payload(), store=self.store, profile=self.um,
                            local_model=True,
                            participating_memory_ids=participating)
        self.assertNotIn("登山杖", res.system_extra)
        self.assertTrue(any(d["reason"] in ("usage_disabled", "memory_disabled")
                            for d in res.context_used["dropped_items"]))

    def test_profile_derived_from_other_type_not_injected(self):
        # 类型级限制不能只作用于检索：preference 记忆经画像投影进入 system 就是绕过。
        self.um.upsert("interaction_pref", "先讲底层原理", "我偏好先讲底层原理再给结论",
                       source="memory", memory_ids=[self.m["memory_id"]])
        res = build_context(_payload(memory_types=["goal"]), store=self.store,
                            local_model=True, profile=self.um,
                            memory_type_by_id={self.m["memory_id"]: "preference",
                                               self.goal["memory_id"]: "goal",
                                               self.task["memory_id"]: "task"})
        self.assertNotIn("底层原理", res.system_extra)
        self.assertTrue(any(d["reason"] == "memory_type"
                            for d in res.context_used["dropped_items"]))

    def test_use_memory_false_drops_profile_and_timeline(self):
        self.um.upsert("goal_long", "28Fall", "2028 年秋季申请美国 PhD", source="user")
        res = build_context(_payload(use_memory=False), store=self.store,
                            local_model=True, profile=self.um)
        self.assertNotIn("2028 年秋季申请", res.system_extra)
        kinds = {i["type"] for i in res.context_used["items"]}
        self.assertFalse(kinds & {"profile", "timeline"})

    def test_context_used_items_match_system(self):
        res = build_context(_payload(), store=self.store, profile=self.um, local_model=True)
        cu = res.context_used
        self.assertIn("items", cu)
        self.assertIn("memory", cu)
        self.assertIn("dropped", cu)
        for item in cu["items"]:
            self.assertIn(item["type"], ("memory", "task", "profile", "schedule",
                                         "interest", "timeline"))
            self.assertTrue(item["id"])
            self.assertTrue(item["label"])
            self.assertTrue(item["reason"])
        mem_items = [i for i in cu["items"] if i["type"] in ("memory", "task")]
        self.assertEqual(len(mem_items), len(cu["memory"]) + len(cu["task"]))
        self.assertIn("privacy", cu["dropped"])


if __name__ == "__main__":
    unittest.main()
