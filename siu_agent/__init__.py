# -*- coding: utf-8 -*-
"""SIU Alpha 集成线：Persona 层与 Agent Runtime 契约包。

本包当前只提供结构体、校验与错误码常量；执行链路为空实现（Day2 接线）。
不触网、不读库、不被现有代理引用。
"""

from siu_agent.persona import (
    ERR_BAD_REQUEST,
    ERR_CONFLICT,
    ERR_FORBIDDEN,
    ERR_INTERNAL,
    ERR_NOT_FOUND,
    ERR_RATE_LIMITED,
    ERR_UNAUTHORIZED,
    CONTRACT_ERROR_CODES,
    ERROR_MESSAGES,
    PersonaBudget,
    PersonaEngine,
    PersonaReply,
    PersonaRequest,
    ValidationResult,
    validate_persona_request,
)
from siu_agent.runtime import (
    RuntimeBudget,
    RuntimeCallRecord,
    RuntimeEngine,
    ToolCall,
    ToolRegistry,
    ToolResult,
    ToolSpec,
    validate_tool_call,
)

__version__ = "0.1.0-alpha"

__all__ = [
    # 错误码
    "ERR_BAD_REQUEST",
    "ERR_UNAUTHORIZED",
    "ERR_FORBIDDEN",
    "ERR_NOT_FOUND",
    "ERR_CONFLICT",
    "ERR_RATE_LIMITED",
    "ERR_INTERNAL",
    "CONTRACT_ERROR_CODES",
    "ERROR_MESSAGES",
    # Persona 结构体与执行器
    "PersonaRequest",
    "PersonaReply",
    "PersonaBudget",
    "PersonaEngine",
    "ValidationResult",
    "validate_persona_request",
    # Runtime 结构体与执行器
    "ToolSpec",
    "ToolCall",
    "ToolResult",
    "RuntimeBudget",
    "RuntimeCallRecord",
    "ToolRegistry",
    "RuntimeEngine",
    "validate_tool_call",
]
