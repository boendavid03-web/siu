# -*- coding: utf-8 -*-
"""模型输出标记校验器的单元测试（siu_markers.py）。

为什么需要：旧流程里前端正则抠出 [[SIU_XXX {...}]] 就直接改用户状态，
模型被附件注入诱导输出畸形/越权标记时会污染真实数据。这里验证白名单与字段校验有效。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from siu_markers import MARKER_KINDS, parse_markers, strip_markers  # noqa: E402


class MarkerValidationTest(unittest.TestCase):
    def test_valid_memory_marker(self):
        r = parse_markers('好。[[SIU_MEMORY {"text":"决定走具身智能方向","section":"方向"}]]')
        self.assertEqual(len(r["markers"]), 1)
        self.assertEqual(r["markers"][0]["payload"]["section"], "方向")
        self.assertEqual(r["clean"], "好。")
        self.assertEqual(r["rejected"], [])

    def test_unknown_kind_rejected(self):
        r = parse_markers('[[SIU_SHELL {"cmd":"rm -rf /"}]]')
        self.assertEqual(r["markers"], [])
        self.assertEqual(len(r["rejected"]), 1)
        self.assertIn("未知标记类型", r["rejected"][0]["error"])

    def test_forbidden_override_fields_rejected(self):
        r = parse_markers('[[SIU_TASK {"title":"买书","user_id":"u_victim"}]]')
        self.assertEqual(r["markers"], [])
        self.assertIn("越权字段", r["rejected"][0]["error"])

    def test_type_and_range_validation(self):
        cases = [
            ('[[SIU_TASK {"title":""}]]', "title"),
            ('[[SIU_EXPENSE {"amount":-5,"note":"x"}]]', "amount"),
            ('[[SIU_TASK {"title":"买书","weight":9}]]', "weight"),
            ('[[SIU_PUSH {"enabled":true,"freq":"hourly","time":"12:30"}]]', "freq"),
            ('[[SIU_PUSH {"enabled":true,"freq":"daily","time":"25:99"}]]', "time"),
            ('[[SIU_SCHEDULE {"course":"通信原理","day":"周八","time":"08:00"}]]', "day"),
            ('[[SIU_MEMORY {"text":"x","section":"瞎写"}]]', "section"),
        ]
        for text, needle in cases:
            r = parse_markers(text)
            self.assertEqual(r["markers"], [], text)
            self.assertIn(needle, r["rejected"][0]["error"], text)

    def test_malformed_json_rejected(self):
        r = parse_markers('[[SIU_MEMORY {"text":"缺右括号"]]')
        self.assertEqual(r["markers"], [])
        self.assertTrue(r["rejected"])

    def test_per_kind_limit(self):
        text = "".join('[[SIU_MEMORY {"text":"记忆%d","section":"偏好"}]]' % i for i in range(8))
        r = parse_markers(text)
        self.assertEqual(len(r["markers"]), 5)
        self.assertEqual(len(r["rejected"]), 3)
        self.assertIn("超过", r["rejected"][0]["error"])

    def test_truncated_tail_removed(self):
        r = parse_markers('正常回答。[[SIU_MEMO')
        self.assertEqual(r["clean"], "正常回答。")
        self.assertEqual(r["markers"], [])

    def test_strip_markers_keeps_text(self):
        raw = '第一段。[[SIU_TASK {"title":"写作业"}]]\n第二段。'
        out = strip_markers(raw)
        self.assertNotIn("SIU_", out)
        self.assertIn("第一段", out)
        self.assertIn("第二段", out)

    def test_spec_covers_expected_kinds(self):
        for k in ("SIU_TASK", "SIU_HABIT", "SIU_MEMORY", "SIU_INTEREST", "SIU_EXPENSE",
                  "SIU_SCHEDULE", "SIU_CANDIDATE", "SIU_PUSH", "SIU_MODE"):
            self.assertIn(k, MARKER_KINDS)

    def test_candidate_payload_size_limit(self):
        big = '[[SIU_CANDIDATE {"kind":"memory","payload":{"text":"%s"}}]]' % ("x" * 2000)
        r = parse_markers(big)
        self.assertEqual(r["markers"], [])
        self.assertTrue(r["rejected"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
