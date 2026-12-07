# -*- coding: utf-8 -*-
"""Persona 引擎 smoke 测试（假模型，不触网）。

证据口径：
- 真跑 ``PersonaEngine.respond_multi``；假 llm 记录每次调用；
- 调用次数 = 成功角色数 + 1（综合段）；
- 两段回答文本不同；综合段同时引用两方要点；
- 自定义人格走同一路径；失败角色槽位降级，其它角色与综合段不受影响；
- 角色数 / 入参超限返回错误码，不抛未捕获异常。

运行（项目根目录）::

    python -m unittest tests.test_persona_engine -v
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from siu_agent.persona import (  # noqa: E402
    ERR_BAD_REQUEST,
    ERR_RATE_LIMITED,
    FALLBACK_REPLY,
    MAX_PERSONAS_PER_CALL,
    PersonaBudget,
    PersonaEngine,
)

PERSONAS_PATH = REPO_ROOT / "personas.json"


class FakeLLM:
    """记录调用的假模型；behavior 可按 persona_id 指定文本或抛异常。"""

    def __init__(self, behavior: dict | None = None):
        self.calls: list[dict] = []
        self.behavior = behavior or {}

    def __call__(self, prompt: str, *, persona_id: str, budget, role: str) -> str:
        self.calls.append(
            {
                "prompt": prompt,
                "persona_id": persona_id,
                "role": role,
                "budget": budget,
            }
        )
        if role == "synthesis":
            # 综合段原样带回输入，便于断言两方要点都被吸收
            return "综合两方要点如下：\n" + prompt
        behavior = self.behavior.get(persona_id)
        if isinstance(behavior, Exception):
            raise behavior
        if behavior:
            return behavior
        return f"回答-{persona_id}"


def _load_ids() -> list[str]:
    data = json.loads(PERSONAS_PATH.read_text(encoding="utf-8"))
    return [item["id"] for item in data["types"]]


class TestPersonaEngineSmoke(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = PersonaEngine(personas_path=PERSONAS_PATH)

    # 1. 注册表：16 个人格，带 id / name / 一句话风格描述 --------------------

    def test_list_personas_returns_16_with_summary(self):
        personas = self.engine.list_personas()
        self.assertEqual(len(personas), 16)
        for p in personas:
            self.assertIn("id", p)
            self.assertIn("name", p)
            self.assertTrue(p["summary"].strip())
        ids = [p["id"] for p in personas]
        self.assertEqual(len(set(ids)), 16)

    # 2. 多人格同题：调用次数 = 角色数 + 1（综合），两段回答不同 -------------

    def test_respond_multi_call_count_and_distinct_replies(self):
        behavior = {
            "INTJ": "框架先行：先定目标、约束与可验证的下一步。",
            "INTP": "先问定义，再并列比较几种可能，找证据最足的那块。",
        }
        llm = FakeLLM(behavior)
        result = self.engine.respond_multi(
            "该不该通宵赶论文？", ["INTJ", "INTP"], llm,
            budget=PersonaBudget(),
        )

        self.assertTrue(result["ok"])
        replies = result["replies"]
        self.assertEqual(len(replies), 2)
        # 2 个角色 + 1 次综合 = 3 次模型调用
        self.assertEqual(len(llm.calls), 3)
        persona_calls = [c for c in llm.calls if c["role"] == "persona"]
        syn_calls = [c for c in llm.calls if c["role"] == "synthesis"]
        self.assertEqual(len(persona_calls), 2)
        self.assertEqual(len(syn_calls), 1)

        texts = [r.reply_text for r in replies]
        self.assertNotEqual(texts[0], texts[1])
        self.assertIn("框架", texts[0])
        self.assertIn("定义", texts[1])

    # 3. 综合段必须同时吸收两方要点 ------------------------------------------

    def test_synthesis_references_both_sides(self):
        behavior = {
            "INTJ": "框架先行，先把目标和约束钉死。",
            "INTP": "先厘清定义，再比较几种可行路径。",
        }
        llm = FakeLLM(behavior)
        result = self.engine.respond_multi(
            "如何规划这个学期？", ["INTJ", "INTP"], llm,
        )
        synthesis = result["synthesis"]
        self.assertTrue(synthesis.ok)
        self.assertIn("框架", synthesis.reply_text)
        self.assertIn("定义", synthesis.reply_text)

    # 4. 自定义人格：name + style 走同一条路径，prompt 带上自定义风格 --------

    def test_custom_persona_takes_effect(self):
        custom = {
            "id": "CUSTOM_MA",
            "name": "老马",
            "axes": {"reasoning": "直来直去"},
            "style": {"directness": 0.95, "warmth": 0.2},
            "style_priority": ["directness"],
            "forbidden": ["给对方贴人格标签"],
        }
        llm = FakeLLM()
        result = self.engine.respond_multi(
            "给点建议", ["CUSTOM_MA"], llm,
            custom_personas=[custom],
        )
        self.assertTrue(result["ok"])
        reply = result["replies"][0]
        self.assertEqual(reply.persona_id, "CUSTOM_MA")
        self.assertTrue(reply.ok)

        persona_call = next(c for c in llm.calls if c["role"] == "persona")
        self.assertIn("老马", persona_call["prompt"])
        self.assertIn("directness=0.95", persona_call["prompt"])
        self.assertIn("warmth=0.2", persona_call["prompt"])
        self.assertIn("给对方贴人格标签", persona_call["prompt"])

    # 5. 某角色失败：槽位降级给兜底文案，其它角色与综合段照常 ----------------

    def test_failed_persona_degrades_without_breaking_others(self):
        behavior = {
            "INTJ": RuntimeError("model down"),
            "INTP": "先问定义，再并列比较。",
            "ENTJ": "排好三步顺序和期限，今天先动第一步。",
        }
        llm = FakeLLM(behavior)
        result = self.engine.respond_multi(
            "先做哪一步？", ["INTJ", "INTP", "ENTJ"], llm,
        )
        replies = result["replies"]
        by_id = {r.persona_id: r for r in replies}

        failed = by_id["INTJ"]
        self.assertFalse(failed.ok)
        self.assertTrue(failed.degraded)
        self.assertEqual(failed.reply_text, FALLBACK_REPLY)
        self.assertEqual(failed.degrade_reason, "model_unavailable")

        ok_ones = [by_id["INTP"], by_id["ENTJ"]]
        for reply in ok_ones:
            self.assertTrue(reply.ok, msg=reply.error)
            self.assertFalse(reply.degraded)

        # 失败 1 个，成功 2 个 → 仍触发 1 次综合调用
        self.assertEqual(len(llm.calls), 4)
        syn = result["synthesis"]
        self.assertTrue(syn.ok)
        self.assertIn("定义", syn.reply_text)
        self.assertIn("顺序", syn.reply_text)

    # 6. 角色数超限：拒绝并返回 429，不调用模型，不抛异常 --------------------

    def test_over_limit_personas_rejected_with_error_code(self):
        ids = _load_ids()[: MAX_PERSONAS_PER_CALL + 1]
        llm = FakeLLM()
        result = self.engine.respond_multi("问题", ids, llm)

        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], ERR_RATE_LIMITED)
        self.assertEqual(result["replies"], [])
        self.assertIsNone(result["synthesis"])
        self.assertEqual(llm.calls, [])

    # 7. 空问题：400 拒绝，不调用模型 ---------------------------------------

    def test_empty_question_rejected_bad_request(self):
        llm = FakeLLM()
        result = self.engine.respond_multi("   ", ["INTJ"], llm)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], ERR_BAD_REQUEST)
        self.assertEqual(llm.calls, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
