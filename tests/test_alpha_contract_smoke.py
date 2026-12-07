# -*- coding: utf-8 -*-
"""Alpha 契约 smoke 测试。

覆盖口径：
- `siu_agent` 包可 import，结构体可构造；
- `validate_persona_request()` / `validate_tool_call()` 对合法/非法输入分别
  返回 Ok 与对应错误码；
- 错误码常量与 `docs/alpha/PERSONA_CONTRACT.md`、`RUNTIME_CONTRACT.md` 的
  错误码表一致；
- 执行器入口当前为 `NotImplementedError("Day2 实现")`，不会被误接线。

运行（项目根目录）::

    python -m unittest tests.test_alpha_contract_smoke -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import siu_agent  # noqa: E402
from siu_agent.persona import (  # noqa: E402
    CONTRACT_ERROR_CODES,
    ERR_BAD_REQUEST,
    ERR_CONFLICT,
    ERR_FORBIDDEN,
    ERR_INTERNAL,
    ERR_NOT_FOUND,
    ERR_RATE_LIMITED,
    ERR_UNAUTHORIZED,
    ERROR_MESSAGES,
    PersonaBudget,
    PersonaEngine,
    PersonaReply,
    PersonaRequest,
    validate_persona_request,
)
from siu_agent.runtime import (  # noqa: E402
    RuntimeBudget,
    RuntimeCallRecord,
    RuntimeEngine,
    ToolCall,
    ToolRegistry,
    ToolResult,
    ToolSpec,
    validate_tool_call,
)


# 契约文档固定字段名（与 dataclass 字段一一对应）
PERSONA_REQUEST_FIELDS = {
    "persona_id", "user_id", "message", "session_id",
    "context_memory_ids", "context_profile_dimensions", "metadata",
}
PERSONA_REPLY_FIELDS = {
    "ok", "persona_id", "reply_text", "used_memory_ids",
    "used_profile_dimensions", "degraded", "degrade_reason",
    "tokens_used", "error",
}
TOOL_SPEC_FIELDS = {
    "name", "description", "category", "parameters_schema",
    "timeout_seconds", "requires_confirmation", "idempotent",
}
TOOL_CALL_FIELDS = {
    "call_id", "tool_name", "arguments", "idempotency_key",
    "persona_id", "user_id", "confirmation_id",
}
TOOL_RESULT_FIELDS = {
    "ok", "call_id", "tool_name", "output", "error_code",
    "error_message", "duration_ms",
}
RUNTIME_BUDGET_FIELDS = {
    "max_parallel_personas", "max_tool_steps",
    "tool_timeout_seconds", "max_tool_output_bytes",
}
AUDIT_RECORD_FIELDS = {
    # 契约原字段
    "call_id", "persona_id", "user_id", "tool_name", "arguments_summary",
    "status", "started_at", "duration_ms", "confirmation_id", "result_code",
    # Day2 实现新增的同义字段（契约 §9 已记录）
    "arguments_digest", "elapsed_ms", "confirmed",
}


def _field_names(obj) -> set:
    return {f.name for f in obj.__dataclass_fields__.values()}


class TestPersonaContractSmoke(unittest.TestCase):
    # -- import 与结构体构造 -------------------------------------------------

    def test_package_exposes_version(self):
        self.assertTrue(hasattr(siu_agent, "__version__"))
        self.assertEqual(siu_agent.__version__, "0.1.0-alpha")

    def test_persona_dataclasses_constructible(self):
        req = PersonaRequest(
            persona_id="INTP",
            user_id="u_local",
            message="拆解一下这条需求",
            session_id="s_1",
        )
        reply = PersonaReply(ok=True, persona_id="INTP")
        budget = PersonaBudget()
        self.assertEqual(req.persona_id, "INTP")
        self.assertIsInstance(reply.used_memory_ids, list)
        self.assertEqual(budget.max_input_tokens, 4000)

    def test_persona_field_names_match_doc(self):
        self.assertEqual(_field_names(PersonaRequest), PERSONA_REQUEST_FIELDS)
        self.assertEqual(_field_names(PersonaReply), PERSONA_REPLY_FIELDS)

    # -- Persona 请求校验 ----------------------------------------------------

    def test_validate_persona_request_ok(self):
        req = PersonaRequest(
            persona_id="INTJ",
            user_id="u_local",
            message="定个框架",
            session_id="s_2",
            context_memory_ids=["m_1"],
            context_profile_dimensions=["skill"],
            metadata={"source": "smoke"},
        )
        result = validate_persona_request(req)
        self.assertTrue(result.ok)
        self.assertIsNone(result.error_code)

    def test_validate_persona_request_rejects_invalid(self):
        base = dict(persona_id="INTJ", user_id="u_local",
                    message="hi", session_id="s_3")
        bad_cases = [
            {**base, "persona_id": ""},
            {**base, "user_id": "  "},
            {**base, "message": ""},
            {**base, "session_id": None},
            {**base, "context_memory_ids": ["m_1", 2]},
            {**base, "context_profile_dimensions": "skill"},
            {**base, "metadata": ["not", "dict"]},
        ]
        for idx, case in enumerate(bad_cases):
            req = PersonaRequest(**case)
            result = validate_persona_request(req)
            self.assertFalse(result.ok, msg=f"case {idx} 应判非法")
            self.assertEqual(result.error_code, ERR_BAD_REQUEST, msg=f"case {idx}")

    # -- Runtime 结构体构造与字段 -------------------------------------------

    def test_runtime_dataclasses_constructible(self):
        spec = ToolSpec(name="memory.search", description="只读检索记忆",
                        category="read")
        call = ToolCall(call_id="c_1", tool_name="memory.search",
                         arguments={"q": "世界模型"})
        result = ToolResult(ok=True, call_id="c_1", tool_name="memory.search")
        budget = RuntimeBudget()
        record = RuntimeCallRecord(call_id="c_1", persona_id="INTJ",
                                   user_id="u_local", tool_name="memory.search")
        self.assertEqual(spec.category, "read")
        self.assertEqual(call.idempotency_key, None)
        self.assertEqual(result.duration_ms, 0)
        self.assertGreaterEqual(budget.max_tool_steps, 1)
        self.assertEqual(record.status, "pending")

    def test_runtime_field_names_match_doc(self):
        self.assertEqual(_field_names(ToolSpec), TOOL_SPEC_FIELDS)
        self.assertEqual(_field_names(ToolCall), TOOL_CALL_FIELDS)
        self.assertEqual(_field_names(ToolResult), TOOL_RESULT_FIELDS)
        self.assertEqual(_field_names(RuntimeBudget), RUNTIME_BUDGET_FIELDS)
        self.assertEqual(_field_names(RuntimeCallRecord), AUDIT_RECORD_FIELDS)

    # -- Runtime 调用校验 ----------------------------------------------------

    def test_validate_tool_call_ok(self):
        call = ToolCall(
            call_id="c_2", tool_name="memory.search",
            arguments={"q": "VLA"}, idempotency_key="k_1",
            persona_id="INTJ", user_id="u_local",
        )
        result = validate_tool_call(call)
        self.assertTrue(result.ok)

    def test_validate_tool_call_rejects_invalid(self):
        bad_calls = [
            ToolCall(call_id="", tool_name="memory.search"),
            ToolCall(call_id="c_3", tool_name=""),
            ToolCall(call_id="c_3", tool_name="memory.search", arguments="bad"),
            ToolCall(call_id="c_3", tool_name="memory.search",
                     idempotency_key=123),
            ToolCall(call_id="c_3", tool_name="memory.search",
                     confirmation_id=456),
        ]
        for call in bad_calls:
            result = validate_tool_call(call)
            self.assertFalse(result.ok)
            self.assertEqual(result.error_code, ERR_BAD_REQUEST)

    # -- 错误码常量与文档一致性 ---------------------------------------------

    def test_error_code_constants_match_docs(self):
        expected = {
            ERR_BAD_REQUEST: 400,
            ERR_UNAUTHORIZED: 401,
            ERR_FORBIDDEN: 403,
            ERR_NOT_FOUND: 404,
            ERR_CONFLICT: 409,
            ERR_RATE_LIMITED: 429,
            ERR_INTERNAL: 500,
        }
        for const, http_code in expected.items():
            self.assertEqual(const, http_code)
        self.assertEqual(CONTRACT_ERROR_CODES, frozenset(expected.values()))

    def test_error_messages_cover_all_codes(self):
        for code in CONTRACT_ERROR_CODES:
            msg = ERROR_MESSAGES.get(code)
            self.assertTrue(msg, f"错误码 {code} 缺中文文案")
            self.assertIsInstance(msg, str)

    # -- 注册表可注册/查询，但不执行 ----------------------------------------

    def test_tool_registry_register_and_get(self):
        registry = ToolRegistry()
        spec = ToolSpec(name="memory.search", description="只读检索记忆",
                        category="read")
        registry.register(spec)
        self.assertEqual(registry.get("memory.search").category, "read")
        self.assertEqual(len(registry.list_tools()), 1)

    def test_tool_registry_rejects_duplicate_and_unknown(self):
        registry = ToolRegistry()
        registry.register(ToolSpec(name="t.a", description="x", category="read"))
        with self.assertRaises(ValueError):
            registry.register(ToolSpec(name="t.a", description="y", category="read"))
        with self.assertRaises(KeyError):
            registry.get("t.not_exist")

    # -- 执行器当前为空实现，调用必须抛 NotImplementedError -----------------

    def test_executors_implemented_after_day2(self):
        """Day2 之后：Persona 引擎真实现，Runtime 注册表可用；不再要求抛 NotImplementedError。"""
        persona_engine = PersonaEngine()
        runtime_engine = RuntimeEngine()
        req = PersonaRequest(persona_id="INTP", user_id="u_local",
                             message="hi", session_id="s_4")
        call = ToolCall(call_id="c_4", tool_name="t.a")

        # Persona：list_personas 真读 personas.json；respond 需要注入 llm（缺 llm 属调用方错误）
        personas = persona_engine.list_personas()
        self.assertGreaterEqual(len(personas), 2)
        with self.assertRaises(TypeError):
            persona_engine.respond(req)

        # Runtime：未注册工具必须明确拒绝（404），而不是静默成功或抛不可捕获异常
        result = runtime_engine.dispatch(call)
        self.assertIn("404", str(getattr(result, "result_code", result)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
