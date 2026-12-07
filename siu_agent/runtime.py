# -*- coding: utf-8 -*-
"""SIU Alpha · Agent Runtime 契约与空实现。

本模块只定义接口契约：工具注册条目、调用/结果结构体、调度预算、审计记录
与请求校验。**不接线、不访问网络、不执行任何真实工具**；核心执行方法在
Day2 实现，当前被调用时 raise ``NotImplementedError``。

字段名与 ``docs/alpha/RUNTIME_CONTRACT.md`` 一一对应；改字段名必须先改契约
文档，再改代码，最后补 smoke。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from siu_agent.persona import (  # noqa: F401  （错误码常量与校验结果复用）
    ERR_BAD_REQUEST,
    ERR_CONFLICT,
    ERR_FORBIDDEN,
    ERR_INTERNAL,
    ERR_NOT_FOUND,
    ERR_RATE_LIMITED,
    ERR_UNAUTHORIZED,
    ValidationResult,
    is_nonempty_str,
)

#: 工具分级：read = 只读，write = 写操作（必须用户确认后执行）
TOOL_CATEGORIES = ("read", "write")


# ---------------------------------------------------------------------------
# 结构体
# ---------------------------------------------------------------------------


@dataclass
class ToolSpec:
    """工具注册表条目（声明式元数据，不携带执行函数）。"""

    #: 工具名，全局唯一，形如 ``memory.search``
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
    #: 幂等键；重复键的并发调用只有一个生效，其余返回 409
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
    """审计落盘记录（每次调用一条 JSONL；不记录文件正文与敏感内容）。"""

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


# ---------------------------------------------------------------------------
# 工具注册表（空实现可注册/查询，不携带执行函数）
# ---------------------------------------------------------------------------


class ToolRegistry:
    """工具注册表：声明式清单，供 Runtime 按名查 ToolSpec。"""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        """登记工具；重名拒绝注册（409 语义在路由层映射）。"""
        if spec.name in self._tools:
            raise ValueError(f"工具已注册: {spec.name}")
        if spec.category not in TOOL_CATEGORIES:
            raise ValueError(f"工具分级非法: {spec.category}")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec:
        """按名取工具；未注册由调用方映射为 404。"""
        if name not in self._tools:
            raise KeyError(name)
        return self._tools[name]

    def list_tools(self) -> list[ToolSpec]:
        """列出全部已注册工具。"""
        return list(self._tools.values())


# ---------------------------------------------------------------------------
# 执行器（空实现：Day2 接线，当前不可被调用）
# ---------------------------------------------------------------------------


class RuntimeEngine:
    """Agent Runtime 执行器。

    契约固定的调用入口；实现完成前任何方法调用都 raise NotImplementedError，
    避免被误接线到现有代理上。
    """

    def __init__(
        self,
        registry: Optional[ToolRegistry] = None,
        budget: Optional[RuntimeBudget] = None,
    ) -> None:
        self.registry = registry or ToolRegistry()
        self.budget = budget or RuntimeBudget()

    def execute_call(self, call: ToolCall) -> ToolResult:
        """执行单次工具调用；Day2 实现。"""
        raise NotImplementedError("Day2 实现")

    def dispatch(self, persona_requests: list[Any]) -> list[Any]:
        """多人格并行调度与结果汇总；Day2 实现。"""
        raise NotImplementedError("Day2 实现")
