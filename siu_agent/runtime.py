# -*- coding: utf-8 -*-
"""SIU Alpha · Agent Runtime（Day2 最小可演示闭环）。

本模块落地契约骨架为可执行的最小闭环：

一句话任务 → :meth:`RuntimeEngine.plan` 规划步骤 →
:meth:`RuntimeEngine.dispatch` 调只读工具拿事实 → :meth:`RuntimeEngine.propose`
生成可执行方案 → 用户确认（带 ``confirmation_id`` / ``confirm_token``）→
``write_todo`` 落待办。

本批交付口径（降级 MVP）：
- 1 个只读工具 :mod:`read_todos`（读注入目录下的 ``todos.json``）；
- 1 个写工具 :mod:`write_todo`（必须带确认凭证，缺凭证直接拒绝、绝不落盘）。

设计约束（与 ``docs/alpha/RUNTIME_CONTRACT.md`` 对齐）：
- ``dispatch`` 是统一入口：形状校验、404 查册、超时、幂等键缓存、审计记录齐全。
- 本模块**不接 HTTP 路由、不连真实模型、不读 ``user_states/``；外部数据源全部
  通过 :class:`RuntimeBindings` 注入。测试一律使用临时目录自造 fixture。
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any, Callable, Optional

from siu_agent.persona import (  # noqa: F401  （错误码常量与校验结果复用）
    ERR_BAD_REQUEST,
    ERR_FORBIDDEN,
    ERR_INTERNAL,
    ERR_NOT_FOUND,
    ValidationResult,
    is_nonempty_str,
)

#: 工具分级：read = 只读，write = 写操作（必须用户确认后执行）
TOOL_CATEGORIES = ("read", "write")

#: 审计状态机取值（契约 §7.1）
AUDIT_STATUSES = ("pending", "confirmed", "done", "rejected", "failed")

#: 单实例工具步数上限兜底（规则规划不得超过此数）
_MAX_PLAN_STEPS = 3


# ---------------------------------------------------------------------------
# 结构体
# ---------------------------------------------------------------------------


@dataclass
class ToolSpec:
    """工具注册表条目（声明式元数据，不携带执行函数）。"""

    #: 工具名，全局唯一
    name: str
    #: 工具用途一句话说明
    description: str
    #: 分级：``read`` 只读 / ``write`` 写操作
    category: str
    #: 参数 JSON Schema（dict 形式，键名与 ToolCall.arguments 对应）
    parameters_schema: dict[str, Any] = field(default_factory=dict)
    #: 单次工具调用超时（秒）
    timeout_seconds: int = 10
    #: 写操作必须为 True；执行前要拿到用户确认 ID
    requires_confirmation: bool = False
    #: 是否幂等：同 idempotency_key 重复调用不产生第二次副作用
    idempotent: bool = False


@dataclass
class ToolCall:
    """单次工具调用请求。"""

    #: 调用唯一 ID（服务端生成或调用方提供，审计主键）
    call_id: str
    #: 目标工具名，必须命中注册表
    tool_name: str
    #: 调用参数，结构受 ToolSpec.parameters_schema 约束
    arguments: dict[str, Any] = field(default_factory=dict)
    #: 幂等键；重复键的重复调用返回上次结果，不重复执行
    idempotency_key: Optional[str] = None
    #: 发起调用的人格标识（上下文隔离用）
    persona_id: str = ""
    #: 发起用户，按 user_id 隔离
    user_id: str = ""
    #: 用户确认 ID；写操作缺省或无效时拒绝执行（不依赖 prompt 自觉）
    confirmation_id: Optional[str] = None


@dataclass
class ToolResult:
    """单次工具调用结果。失败必须如实回传，不允许模型编造成功。"""

    #: 工具是否执行成功
    ok: bool
    #: 回显调用 ID
    call_id: str
    #: 回显工具名
    tool_name: str
    #: 工具输出（截断后）；失败时为 None
    output: Any = None
    #: 失败对应的错误码（见契约错误码表）；成功为 None
    error_code: Optional[int] = None
    #: 失败原因摘要；成功为 None
    error_message: Optional[str] = None
    #: 执行耗时（毫秒）
    duration_ms: int = 0


@dataclass
class RuntimeBudget:
    """调度与并发预算。"""

    #: 并行人格实例上限
    max_parallel_personas: int = 3
    #: 单次调度内每个实例的工具步数上限（防止无限自主循环）
    max_tool_steps: int = 3
    #: 单个工具调用超时（秒），与 ToolSpec.timeout_seconds 取更严者
    tool_timeout_seconds: int = 10
    #: 单个工具输出落上下文的字节上限，超出截断
    max_tool_output_bytes: int = 4096


@dataclass
class RuntimeCallRecord:
    """审计落盘记录（每次调用一条；不记录文件正文与敏感内容）。

    契约字段见 ``docs/alpha/RUNTIME_CONTRACT.md`` §7.1；另附 ``arguments_digest`` /
    ``elapsed_ms`` / ``confirmed`` 三个便于 smoke 断言的同义字段。
    """

    #: 调用 ID，审计主键
    call_id: str
    #: 发起人格
    persona_id: str
    #: 发起用户
    user_id: str
    #: 工具名
    tool_name: str
    #: 参数摘要（脱敏后，仅含键名与类型，不含敏感正文）
    arguments_summary: str = ""
    #: 状态：``pending | confirmed | done | rejected | failed``
    status: str = "pending"
    #: ISO8601 开始时间
    started_at: Optional[str] = None
    #: 执行耗时（毫秒）
    duration_ms: int = 0
    #: 用户确认 ID（写操作必填；只读为 None）
    confirmation_id: Optional[str] = None
    #: 结果错误码；成功为 None
    result_code: Optional[int] = None
    #: 同义摘要字段（smoke 用）
    arguments_digest: str = ""
    #: 同义耗时字段（smoke 用）
    elapsed_ms: int = 0
    #: 本次调用是否已被确认（只读恒为 True；写操作需带有效凭证）
    confirmed: bool = False


@dataclass
class PlanStep:
    """规划出的单步动作。"""

    #: 目标工具名（必须在注册表内）
    tool_name: str
    #: 调用参数
    arguments: dict[str, Any] = field(default_factory=dict)
    #: 这一步为什么要做（给人看的理由）
    reason: str = ""


@dataclass
class RuntimeBindings:
    """外部数据源注入点。

    Runtime 不直接读 ``user_states/``、不直接连库；生产接线时由集成线把真实
    路径 / callable / store 实例注进来。测试一律在临时目录自造 fixture 后注入。
    """

    #: 待办 JSON 路径（read_todos / write_todo 共用）
    todos_path: Optional[str] = None


# ---------------------------------------------------------------------------
# 校验（真可用；不触网、不查库）
# ---------------------------------------------------------------------------


def validate_tool_call(call: ToolCall) -> ValidationResult:
    """校验 ToolCall。

    只做形状校验；工具是否已注册（404）、是否越权（403）、幂等冲突（409）、
    限流（429）在运行期由路由/执行层判定。
    """
    if not is_nonempty_str(call.call_id):
        return ValidationResult(False, ERR_BAD_REQUEST, "call_id 不能为空")
    if not is_nonempty_str(call.tool_name):
        return ValidationResult(False, ERR_BAD_REQUEST, "tool_name 不能为空")
    if not isinstance(call.arguments, dict):
        return ValidationResult(False, ERR_BAD_REQUEST, "arguments 必须是对象")
    if not isinstance(call.persona_id, str) or not isinstance(call.user_id, str):
        return ValidationResult(False, ERR_BAD_REQUEST, "persona_id / user_id 必须是字符串")
    if call.idempotency_key is not None and not isinstance(call.idempotency_key, str):
        return ValidationResult(False, ERR_BAD_REQUEST, "idempotency_key 必须是字符串或 null")
    if call.confirmation_id is not None and not isinstance(call.confirmation_id, str):
        return ValidationResult(False, ERR_BAD_REQUEST, "confirmation_id 必须是字符串或 null")
    return ValidationResult(True)


class _ToolError(Exception):
    """工具执行期可预期错误，携带契约错误码与中文摘要。"""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# 工具注册表
# ---------------------------------------------------------------------------

#: 工具执行函数签名：``handler(engine: RuntimeEngine, call: ToolCall) -> Any``
ToolHandler = Callable[["RuntimeEngine", ToolCall], Any]


class ToolRegistry:
    """工具注册表：声明式清单 + 执行函数绑定。"""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._handlers: dict[str, ToolHandler] = {}

    def register(self, spec: ToolSpec, handler: Optional[ToolHandler] = None) -> None:
        """登记工具；重名拒绝注册（409 语义在路由层映射）。"""
        if spec.name in self._tools:
            raise ValueError(f"工具已注册: {spec.name}")
        if spec.category not in TOOL_CATEGORIES:
            raise ValueError(f"工具分级非法: {spec.category}")
        self._tools[spec.name] = spec
        if handler is not None:
            self._handlers[spec.name] = handler

    def get(self, name: str) -> ToolSpec:
        """按名取工具；未注册由调用方映射为 404。"""
        if name not in self._tools:
            raise KeyError(name)
        return self._tools[name]

    def get_handler(self, name: str) -> ToolHandler:
        """按名取执行函数；未绑定抛 KeyError。"""
        return self._handlers[name]

    def list_tools(self) -> list[ToolSpec]:
        """列出全部已注册工具。"""
        return list(self._tools.values())


# ---------------------------------------------------------------------------
# 内置只读 / 写工具实现
# ---------------------------------------------------------------------------


def _load_todos(path: Optional[str]) -> list[dict]:
    if not path:
        raise _ToolError(ERR_BAD_REQUEST, "待办 fixture 未注入路径")
    p = Path(path)
    if not p.exists():
        raise _ToolError(ERR_NOT_FOUND, "待办 fixture 不存在")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise _ToolError(ERR_INTERNAL, "待办读取失败") from exc
    if not isinstance(data, list):
        raise _ToolError(ERR_INTERNAL, "待办结构应为列表")
    return data


def _read_todos(engine: "RuntimeEngine", call: ToolCall) -> dict[str, Any]:
    return {"todos": _load_todos(engine.bindings.todos_path)}


def _write_todo(engine: "RuntimeEngine", call: ToolCall) -> dict[str, Any]:
    # 确认闸门：缺凭证直接拒绝，不落盘（契约 §5 / §8）。
    token = call.confirmation_id or call.arguments.get("confirm_token")
    if not is_nonempty_str(token):
        raise _ToolError(ERR_FORBIDDEN, "confirmation_required")

    title = str(call.arguments.get("title", "")).strip()
    if not title:
        raise _ToolError(ERR_BAD_REQUEST, "待办标题不能为空")
    note = str(call.arguments.get("note", ""))

    todos = _load_todos(engine.bindings.todos_path)
    new_item = {
        "id": f"t_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}",
        "title": title,
        "note": note,
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    todos.append(new_item)
    Path(engine.bindings.todos_path).write_text(
        json.dumps(todos, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {"added": new_item}


# ---------------------------------------------------------------------------
# 默认注册表装配
# ---------------------------------------------------------------------------


def build_default_registry(bindings: Optional[RuntimeBindings] = None) -> ToolRegistry:
    """装配本批演示工具集：1 只读 + 1 写。"""
    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name="read_todos",
            description="读取现有待办列表（注入目录下的 todos.json）",
            category="read",
            requires_confirmation=False,
            idempotent=True,
        ),
        handler=_read_todos,
    )
    registry.register(
        ToolSpec(
            name="write_todo",
            description="把一条待办写入待办清单（必须带确认凭证）",
            category="write",
            requires_confirmation=True,
            idempotent=True,
            parameters_schema={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "note": {"type": "string"},
                },
                "required": ["title"],
            },
        ),
        handler=_write_todo,
    )
    return registry


# ---------------------------------------------------------------------------
# 规划（规则降级；可注入 llm callable，禁止真连模型）
# ---------------------------------------------------------------------------


def _rule_plan(task: str, available: list[str]) -> list[PlanStep]:
    """关键词规则降级：本批只读闭环围绕待办展开。"""
    picked: list[PlanStep] = []
    if "read_todos" in available:
        picked.append(PlanStep(tool_name="read_todos", reason="先读现有待办，再决定是否新增"))
    return picked[:_MAX_PLAN_STEPS]


# ---------------------------------------------------------------------------
# 执行器
# ---------------------------------------------------------------------------


class RuntimeEngine:
    """Agent Runtime 执行器：规划、调度、审计、幂等与确认闸门。"""

    def __init__(
        self,
        registry: Optional[ToolRegistry] = None,
        budget: Optional[RuntimeBudget] = None,
        bindings: Optional[RuntimeBindings] = None,
        plan_llm: Optional[Callable[[str, list[str]], list[dict[str, Any]]]] = None,
        audit_sink: Optional[Callable[[RuntimeCallRecord], None]] = None,
    ) -> None:
        self.bindings = bindings or RuntimeBindings()
        self.registry = registry or build_default_registry(self.bindings)
        self.budget = budget or RuntimeBudget()
        self._plan_llm = plan_llm
        self._audit_sink = audit_sink
        self._records: list[RuntimeCallRecord] = []
        self._idem: dict[str, ToolResult] = {}
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1)

    # -- 规划 ---------------------------------------------------------------

    def plan(self, task: str, available_tools: Optional[list[str]] = None) -> list[PlanStep]:
        """把一句话任务规划成步骤清单。

        优先调用注入的 ``plan_llm`` callable（测试/集成线注入假实现；**不允许
        在此直连真实模型**）；未注入时走关键词规则降级。
        """
        available = available_tools or [spec.name for spec in self.registry.list_tools()]
        if self._plan_llm is not None:
            raw = self._plan_llm(task, available)
            steps: list[PlanStep] = []
            for item in raw or []:
                steps.append(
                    PlanStep(
                        tool_name=str(item.get("tool_name", "")),
                        arguments=dict(item.get("arguments") or {}),
                        reason=str(item.get("reason", "")),
                    )
                )
            return steps[:_MAX_PLAN_STEPS]
        return _rule_plan(task, available)

    # -- 调度 ---------------------------------------------------------------

    def dispatch(self, call: ToolCall) -> ToolResult:
        """统一单次调用入口：校验 → 查册 → 幂等回放 → 确认闸门 → 超时执行 → 审计。"""
        started_at = _now_iso()
        t0 = perf_counter()

        # 1. 形状校验
        v = validate_tool_call(call)
        if not v.ok:
            return self._finish_failure(call, v.error_code or ERR_BAD_REQUEST, v.message,
                                        started_at, t0, status="rejected")

        # 2. 查册（404）
        try:
            spec = self.registry.get(call.tool_name)
        except KeyError:
            return self._finish_failure(call, ERR_NOT_FOUND, "tool_not_found",
                                        started_at, t0, status="rejected")

        # 3. 幂等键回放：重复键直接返回上次结果，不重复执行。
        if call.idempotency_key:
            with self._lock:
                cached = self._idem.get(call.idempotency_key)
            if cached is not None:
                self._record(call, spec, status="done", elapsed_ms=cached.duration_ms,
                             result_code=cached.error_code, confirmed=cached.ok, replay=True)
                return cached

        # 4. 写操作确认闸门（只读豁免）。
        if spec.requires_confirmation:
            token = call.confirmation_id or call.arguments.get("confirm_token")
            if not is_nonempty_str(token):
                return self._finish_failure(
                    call, ERR_FORBIDDEN, "confirmation_required",
                    started_at, t0, status="rejected",
                )

        # 5. 超时执行
        try:
            handler = self.registry.get_handler(call.tool_name)
            output = self._run_with_timeout(handler, call, spec)
            result = ToolResult(
                ok=True,
                call_id=call.call_id,
                tool_name=call.tool_name,
                output=self._truncate_output(output),
                duration_ms=_elapsed_ms(t0),
            )
        except _ToolError as exc:
            result = ToolResult(
                ok=False,
                call_id=call.call_id,
                tool_name=call.tool_name,
                error_code=exc.code,
                error_message=exc.message,
                duration_ms=_elapsed_ms(t0),
            )
        except Exception:  # noqa: BLE001  工具内部异常如实回传 500，不泄漏堆栈
            result = ToolResult(
                ok=False,
                call_id=call.call_id,
                tool_name=call.tool_name,
                error_code=ERR_INTERNAL,
                error_message="internal_error",
                duration_ms=_elapsed_ms(t0),
            )

        # 6. 幂等缓存 + 审计落记录
        if call.idempotency_key:
            with self._lock:
                self._idem[call.idempotency_key] = result
        confirmed = bool(call.confirmation_id) if spec.category == "write" else True
        status = "done" if result.ok else "failed"
        self._record(call, spec, status=status, elapsed_ms=result.duration_ms,
                     result_code=result.error_code, confirmed=confirmed)
        return result

    def run_many(self, calls: list[ToolCall]) -> list[ToolResult]:
        """顺序调度一批调用；跨人格并行与排队留待集成线（契约 §6）。"""
        return [self.dispatch(call) for call in calls]

    # -- 方案生成 -----------------------------------------------------------

    def propose(self, results: list[ToolResult], task: str) -> str:
        """根据只读工具结果拼出可执行方案文本（纯本地拼装，不调模型）。"""
        lines: list[str] = [f"围绕任务「{task}」，已收集到以下事实："]
        for idx, res in enumerate(results, start=1):
            if res.ok:
                lines.append(f"{idx}. {res.tool_name}：{_preview(res.output)}")
            else:
                lines.append(f"{idx}. {res.tool_name}：读取失败（{res.error_message}）")
        lines.append("建议：确认后把跟进事项写入待办清单；写操作需要再次确认。")
        return "\n".join(lines)

    # -- 审计读取 -----------------------------------------------------------

    def records(self) -> list[RuntimeCallRecord]:
        """返回本实例累计的全部审计记录（副本）。"""
        return list(self._records)

    def get_record(self, call_id: str) -> Optional[RuntimeCallRecord]:
        for rec in self._records:
            if rec.call_id == call_id:
                return rec
        return None

    # -- 内部 ---------------------------------------------------------------

    def _run_with_timeout(self, handler: ToolHandler, call: ToolCall, spec: ToolSpec) -> Any:
        timeout = min(spec.timeout_seconds, self.budget.tool_timeout_seconds)
        future = self._executor.submit(handler, self, call)
        try:
            return future.result(timeout=timeout)
        except FutTimeout as exc:
            raise _ToolError(ERR_INTERNAL, "timeout") from exc

    def _truncate_output(self, output: Any) -> Any:
        try:
            text = json.dumps(output, ensure_ascii=False)
        except (TypeError, ValueError):
            text = str(output)
        if len(text.encode("utf-8")) <= self.budget.max_tool_output_bytes:
            return output
        return {"truncated": True, "preview": text[: self.budget.max_tool_output_bytes]}

    def _finish_failure(
        self,
        call: ToolCall,
        code: int,
        message: str,
        started_at: str,
        t0: float,
        status: str,
    ) -> ToolResult:
        result = ToolResult(
            ok=False,
            call_id=call.call_id,
            tool_name=call.tool_name,
            error_code=code,
            error_message=message,
            duration_ms=_elapsed_ms(t0),
        )
        spec = self.registry.get(call.tool_name) if _registry_has(self.registry, call.tool_name) else None
        self._record(call, spec, status=status, elapsed_ms=result.duration_ms,
                     result_code=code, confirmed=False)
        return result

    def _record(
        self,
        call: ToolCall,
        spec: Optional[ToolSpec],
        *,
        status: str,
        elapsed_ms: int,
        result_code: Optional[int],
        confirmed: bool,
        replay: bool = False,
    ) -> None:
        digest = _args_digest(call.arguments)
        record = RuntimeCallRecord(
            call_id=call.call_id,
            persona_id=call.persona_id,
            user_id=call.user_id,
            tool_name=call.tool_name,
            arguments_summary=digest,
            status=status,
            started_at=_now_iso() if not replay else None,
            duration_ms=elapsed_ms,
            confirmation_id=call.confirmation_id,
            result_code=result_code,
            arguments_digest=digest,
            elapsed_ms=elapsed_ms,
            confirmed=confirmed,
        )
        self._records.append(record)
        if self._audit_sink is not None:
            self._audit_sink(record)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _elapsed_ms(t0: float) -> int:
    return max(0, int((perf_counter() - t0) * 1000))


def _args_digest(arguments: dict[str, Any]) -> str:
    """参数摘要：只留键名与值类型，不落正文。"""
    if not arguments:
        return "{}"
    parts = [f"{key}:{type(value).__name__}" for key, value in sorted(arguments.items())]
    return "{" + ", ".join(parts) + "}"


def _registry_has(registry: ToolRegistry, name: str) -> bool:
    try:
        registry.get(name)
        return True
    except KeyError:
        return False


def _record_titles(items: Any) -> Optional[str]:
    """列表型结果里若每条都有 title，就拼成人类可读摘要；否则返回 None。"""
    if not isinstance(items, (list, tuple)):
        return None
    if not items:
        return "（空）"
    titles = [str(x.get("title")) for x in items if isinstance(x, dict) and x.get("title")]
    if len(titles) != len(items):
        return None
    return "共 %d 条：%s" % (len(titles), "、".join(titles[:5]))


def _preview(output: Any) -> str:
    if output is None:
        return "（空）"
    if isinstance(output, dict):
        # 常见形态 {"todos": [...]}：直接展示条目，而不是原始 JSON
        if len(output) == 1:
            key, val = next(iter(output.items()))
            titles = _record_titles(val)
            if titles:
                return "%s %s" % (key, titles)
        return json.dumps(output, ensure_ascii=False)[:200]
    titles = _record_titles(output)
    if titles:
        return titles
    if isinstance(output, (list, tuple)):
        return json.dumps(list(output), ensure_ascii=False)[:200]
    return str(output)[:200]
