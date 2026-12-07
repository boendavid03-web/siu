# -*- coding: utf-8 -*-
"""Agent Runtime 引擎 smoke（Day2 最小闭环，降级 MVP）。

运行（项目根目录）::

    python -m unittest tests.test_runtime_engine -v

纪律：全部使用临时目录里自造的 fixture；**绝不读取 ``user_states/`` 真实数据**。
覆盖：注册表 1 只读 + 1 写；只读真读到 fixture；写工具缺凭证被拒且文件未变；
带凭证才写入且内容正确；幂等键只执行一次；审计记录字段齐全；端到端
规划 → 顺序只读 → 方案文本 → 确认 → 写待办。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from siu_agent.runtime import (  # noqa: E402
    RuntimeBindings,
    RuntimeEngine,
    ToolCall,
    build_default_registry,
)


class RuntimeEngineFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="siu_runtime_test_"))

        # 待办 fixture（只读 / 写共用）
        self.todos_path = self.tmp / "todos.json"
        self.todos_path.write_text(
            json.dumps(
                [{"id": "t1", "title": "旧待办：复习信号与系统", "status": "pending"}],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        self.bindings = RuntimeBindings(todos_path=str(self.todos_path))
        self.registry = build_default_registry(self.bindings)
        self.engine = RuntimeEngine(registry=self.registry, bindings=self.bindings)

    def _read_todos(self) -> list[dict]:
        return json.loads(self.todos_path.read_text(encoding="utf-8"))

    def _call(self, tool_name: str, arguments: dict | None = None, **kw) -> ToolCall:
        return ToolCall(
            call_id=kw.pop("call_id", f"call-{tool_name}"),
            tool_name=tool_name,
            arguments=arguments or {},
            **kw,
        )


class TestRegistry(RuntimeEngineFixture):
    def test_registry_lists_one_read_one_write(self) -> None:
        specs = self.engine.registry.list_tools()
        names = sorted(spec.name for spec in specs)
        self.assertEqual(names, ["read_todos", "write_todo"])

        read_spec = next(s for s in specs if s.category == "read")
        write_spec = next(s for s in specs if s.category == "write")
        self.assertEqual(read_spec.name, "read_todos")
        self.assertEqual(write_spec.name, "write_todo")
        self.assertTrue(write_spec.requires_confirmation)
        self.assertFalse(read_spec.requires_confirmation)


class TestReadOnlyTool(RuntimeEngineFixture):
    def test_read_todos_hits_fixture_content(self) -> None:
        res = self.engine.dispatch(self._call("read_todos"))
        self.assertTrue(res.ok, res.error_message)
        todos = res.output["todos"]
        self.assertEqual(todos[0]["title"], "旧待办：复习信号与系统")


class TestWriteGate(RuntimeEngineFixture):
    def test_write_todo_without_token_rejected_and_file_unchanged(self) -> None:
        before = self._read_todos()
        res = self.engine.dispatch(self._call(
            "write_todo", {"title": "未确认的待办", "note": "不应落盘"}
        ))
        self.assertFalse(res.ok)
        self.assertEqual(res.error_code, 403)
        self.assertEqual(res.error_message, "confirmation_required")
        # 文件内容必须原样未变
        self.assertEqual(self._read_todos(), before)
        self.assertEqual(len(self._read_todos()), 1)

    def test_write_todo_with_token_writes_correctly(self) -> None:
        res = self.engine.dispatch(self._call(
            "write_todo",
            {"title": "跟进课表安排", "note": "周三机器人学导论前预习"},
            confirmation_id="cf-abc-123",
        ))
        self.assertTrue(res.ok, res.error_message)
        todos = self._read_todos()
        self.assertEqual(len(todos), 2)
        new_item = todos[-1]
        self.assertEqual(new_item["title"], "跟进课表安排")
        self.assertEqual(new_item["note"], "周三机器人学导论前预习")
        self.assertEqual(new_item["status"], "pending")
        self.assertIn("created_at", new_item)

    def test_write_todo_confirm_token_in_arguments_also_accepted(self) -> None:
        res = self.engine.dispatch(self._call(
            "write_todo",
            {"title": "参数内凭证待办", "note": "", "confirm_token": "cf-arg-001"},
        ))
        self.assertTrue(res.ok, res.error_message)
        self.assertEqual(len(self._read_todos()), 2)


class TestIdempotency(RuntimeEngineFixture):
    def test_idempotency_key_executes_only_once(self) -> None:
        # 包装 read_todos 处理器，统计真实执行次数
        original = self.engine.registry.get_handler("read_todos")
        self._handled = {"n": 0}

        def counting(engine, call):
            self._handled["n"] += 1
            return original(engine, call)

        self.engine.registry._handlers["read_todos"] = counting  # type: ignore[attr-defined]

        first = self.engine.dispatch(self._call(
            "read_todos", idempotency_key="idem-key-1", call_id="call-1"
        ))
        second = self.engine.dispatch(self._call(
            "read_todos", idempotency_key="idem-key-1", call_id="call-2"
        ))

        self.assertEqual(self._handled["n"], 1, "同一幂等键只应执行一次")
        self.assertTrue(first.ok)
        self.assertTrue(second.ok)
        self.assertEqual(first.output, second.output)


class TestAudit(RuntimeEngineFixture):
    def test_audit_record_fields_complete_on_read(self) -> None:
        res = self.engine.dispatch(self._call("read_todos", call_id="call-audit-1"))
        self.assertTrue(res.ok, res.error_message)
        record = self.engine.get_record("call-audit-1")
        self.assertIsNotNone(record)

        # 契约字段 + smoke 同义字段
        self.assertEqual(record.tool_name, "read_todos")
        self.assertTrue(record.arguments_summary)
        self.assertEqual(record.arguments_summary, record.arguments_digest)
        self.assertGreaterEqual(record.duration_ms, 0)
        self.assertEqual(record.duration_ms, record.elapsed_ms)
        self.assertIn(record.status, ("pending", "confirmed", "done", "rejected", "failed"))
        self.assertEqual(record.status, "done")
        self.assertTrue(record.confirmed)
        self.assertIsNone(record.result_code)

    def test_audit_record_for_rejected_write(self) -> None:
        res = self.engine.dispatch(self._call(
            "write_todo", {"title": "被拒待办"}, call_id="call-audit-2"
        ))
        self.assertFalse(res.ok)
        record = self.engine.get_record("call-audit-2")
        self.assertIsNotNone(record)
        self.assertEqual(record.tool_name, "write_todo")
        self.assertEqual(record.status, "rejected")
        self.assertFalse(record.confirmed)
        self.assertEqual(record.result_code, 403)

    def test_unregistered_tool_returns_404(self) -> None:
        res = self.engine.dispatch(self._call("no_such_tool"))
        self.assertFalse(res.ok)
        self.assertEqual(res.error_code, 404)


class TestEndToEnd(RuntimeEngineFixture):
    def test_plan_read_propose_confirm_write(self) -> None:
        # 1. 一句话任务 → 规划步骤
        task = "看看现有待办，帮我安排一个跟进事项"
        steps = self.engine.plan(task)
        self.assertGreaterEqual(len(steps), 1)
        self.assertLessEqual(len(steps), 3)
        for step in steps:
            spec = self.engine.registry.get(step.tool_name)
            self.assertEqual(spec.category, "read", "规划阶段只应编排只读工具")

        # 2. 顺序 dispatch 只读工具，收集事实
        results = [self.engine.dispatch(
            ToolCall(call_id=f"call-e2e-{i}", tool_name=s.tool_name, arguments=s.arguments)
        ) for i, s in enumerate(steps)]
        for res in results:
            self.assertTrue(res.ok, res.error_message)

        # 3. 生成可执行方案文本（本地拼装，不调模型）
        proposal = self.engine.propose(results, task)
        self.assertIsInstance(proposal, str)
        self.assertIn("事实", proposal)
        self.assertTrue(any(res.tool_name in proposal for res in results))

        # 4. 用户确认后带凭证写入待办
        write_call = ToolCall(
            call_id="call-e2e-write",
            tool_name="write_todo",
            arguments={"title": "跟进现有待办", "note": "按当前安排推进"},
            confirmation_id="cf-e2e-confirm",
        )
        write_res = self.engine.dispatch(write_call)
        self.assertTrue(write_res.ok, write_res.error_message)

        # 5. 断言待办文件确实多出一条
        todos = self._read_todos()
        self.assertEqual(len(todos), 2)
        self.assertEqual(todos[-1]["title"], "跟进现有待办")
        self.assertEqual(todos[-1]["status"], "pending")


if __name__ == "__main__":
    unittest.main(verbosity=2)
