# -*- coding: utf-8 -*-
"""SIU 2.3 Studio · 生成线单测（generator.py）。

覆盖：
- 模板命中 / 未命中走 generic；无 llm 不抛异常
- 假 llm：合法 JSON、围栏 JSON、首次失败第二次成功（重试恰好一次）、
  两次都失败降级、抛异常降级、JSON 合法但 schema 非法降级
- manifest_from_llm_text 剥围栏 / 坏文本 / None
"""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from siu_studio import generator, templates  # noqa: E402
from siu_studio.manifest import validate_manifest  # noqa: E402


def _llm_manifest_dict() -> dict:
    raw = copy.deepcopy(templates.TEMPLATES[0])
    raw["id"] = "llm-built"
    raw["name"] = "LLM生成模块"
    return raw


class DescribeGeneratorTest(unittest.TestCase):
    # ---------- 无 llm 本地路径 ----------

    def test_no_llm_template_hit(self):
        m = generator.describe_to_manifest("帮我管论文投稿")
        self.assertEqual(m["id"], "paper-manager")
        validate_manifest(m)

    def test_no_llm_generic_fallback(self):
        m = generator.describe_to_manifest("绿植浇水 光照 施肥 修剪")
        self.assertIn("schema", m)
        self.assertGreaterEqual(len(m["schema"]["fields"]), 2)
        validate_manifest(m)

    # ---------- 假 llm 路径 ----------

    def test_llm_valid_json_single_call(self):
        payload = json.dumps(_llm_manifest_dict(), ensure_ascii=False)
        prompts: list[str] = []

        def llm(prompt: str) -> str:
            prompts.append(prompt)
            return payload

        m = generator.describe_to_manifest("随便描述一下", llm=llm)
        self.assertEqual(m["id"], "llm-built")
        self.assertEqual(len(prompts), 1, "首轮成功不应触发重试")
        validate_manifest(m)

    def test_llm_fenced_json(self):
        raw = _llm_manifest_dict()
        payload = "```json\n" + json.dumps(raw, ensure_ascii=False) + "\n```"
        m = generator.describe_to_manifest("x", llm=lambda p: payload)
        self.assertEqual(m["id"], "llm-built")

    def test_llm_first_fail_then_retry_success(self):
        """首轮产出非法 → 带 errors 重试恰好一次，第二轮成功即采用。"""
        good = json.dumps(_llm_manifest_dict(), ensure_ascii=False)
        prompts: list[str] = []
        state = {"calls": 0}

        def llm(prompt: str) -> str:
            prompts.append(prompt)
            state["calls"] += 1
            if state["calls"] == 1:
                return "{oops not json"
            return good

        m = generator.describe_to_manifest("论文投稿", llm=llm)
        self.assertEqual(m["id"], "llm-built")
        self.assertEqual(state["calls"], 2, "应恰好重试一次，共调用两次")
        # 第二次 prompt 必须带上首轮的校验 / 解析错误原因
        self.assertIn("未通过校验", prompts[1])
        validate_manifest(m)

    def test_llm_both_rounds_fail_falls_back(self):
        prompts: list[str] = []

        def llm(prompt: str) -> str:
            prompts.append(prompt)
            return "{oops not json"

        m = generator.describe_to_manifest("论文投稿", llm=llm)
        # 两次都失败 → 降级到本地模板，仍是合法 manifest
        self.assertEqual(m["id"], "paper-manager")
        self.assertEqual(len(prompts), 2, "首轮失败后应重试一次")
        validate_manifest(m)

    def test_llm_raises_falls_back(self):
        def boom(prompt: str) -> str:
            raise RuntimeError("network down")

        m = generator.describe_to_manifest("论文投稿", llm=boom)
        self.assertEqual(m["id"], "paper-manager")
        validate_manifest(m)

    def test_llm_valid_json_but_invalid_schema_falls_back(self):
        bad = _llm_manifest_dict()
        bad["id"] = "Bad ID!"  # 非法 id，校验必失败
        m = generator.describe_to_manifest(
            "论文投稿", llm=lambda p: json.dumps(bad, ensure_ascii=False))
        self.assertEqual(m["id"], "paper-manager")

    # ---------- 输出解析 ----------

    def test_parse_fenced_text(self):
        raw = _llm_manifest_dict()
        text = "这里是说明\n```json\n" + json.dumps(raw, ensure_ascii=False) + "\n```"
        m = generator.manifest_from_llm_text(text)
        self.assertIsNotNone(m)
        self.assertEqual(m["id"], "llm-built")

    def test_parse_bad_text_returns_none(self):
        self.assertIsNone(generator.manifest_from_llm_text("not json at all"))
        self.assertIsNone(generator.manifest_from_llm_text(None))
        self.assertIsNone(generator.manifest_from_llm_text(""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
