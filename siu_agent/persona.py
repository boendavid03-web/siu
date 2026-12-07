# -*- coding: utf-8 -*-
"""SIU Alpha · Persona（人格）层契约与空实现。

本模块只定义接口契约：结构体、请求校验、错误码常量与错误信息映射。
**不接线、不访问网络、不调用模型**；核心执行方法在 Day2 实现，当前被调用时
raise ``NotImplementedError``。

字段名与 ``docs/alpha/PERSONA_CONTRACT.md`` 一一对应；改字段名必须先改契约
文档，再改代码，最后补 smoke。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

# ---------------------------------------------------------------------------
# 错误码常量（与 PERSONA_CONTRACT.md §3 错误码表一致，禁止改语义）
# ---------------------------------------------------------------------------

ERR_BAD_REQUEST = 400
ERR_UNAUTHORIZED = 401
ERR_FORBIDDEN = 403
ERR_NOT_FOUND = 404
ERR_CONFLICT = 409
ERR_RATE_LIMITED = 429
ERR_INTERNAL = 500

#: 错误码 → 中文错误信息（HTTP 响应体 ``error`` 字段的规范文案）
ERROR_MESSAGES: dict[int, str] = {
    ERR_BAD_REQUEST: "请求参数不合法",
    ERR_UNAUTHORIZED: "未登录或身份凭证无效",
    ERR_FORBIDDEN: "无权访问该资源",
    ERR_NOT_FOUND: "资源不存在",
    ERR_CONFLICT: "资源状态冲突",
    ERR_RATE_LIMITED: "请求过于频繁或模型预算已用尽",
    ERR_INTERNAL: "服务内部错误",
}

#: 契约允许使用的错误码集合（smoke 与文档一致性校验用）
CONTRACT_ERROR_CODES = frozenset(ERROR_MESSAGES.keys())


# ---------------------------------------------------------------------------
# 结构体（dataclass 字段名即契约字段名）
# ---------------------------------------------------------------------------


@dataclass
class PersonaRequest:
    """``POST /alpha/persona/respond`` 请求体。"""

    #: 人格标识，对应 personas.json 中的 type id（如 INTJ / INTP）
    persona_id: str
    #: 发起用户，多账号模式下按 user_id 隔离
    user_id: str
    #: 本轮用户消息正文
    message: str
    #: 会话标识；同一会话内的多轮上下文归属于该 session
    session_id: str
    #: 请求注入的长期记忆 id 列表（必须全部通过既有隐私/来源闸门后才可用）
    context_memory_ids: list[str] = field(default_factory=list)
    #: 请求注入的画像维度列表（取值见 siu_user_model.DIMENSIONS）
    context_profile_dimensions: list[str] = field(default_factory=list)
    #: 调用方附加元数据，不透传给模型
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class PersonaReply:
    """``POST /alpha/persona/respond`` 响应体。"""

    #: 业务是否成功；降级返回仍带 ok=False 或 degraded=True，不编造成功
    ok: bool
    #: 回显请求中的 persona_id
    persona_id: str
    #: 人格回复正文
    reply_text: str = ""
    #: 本轮实际进入上下文的记忆 id（脱敏后回显，不含正文）
    used_memory_ids: list[str] = field(default_factory=list)
    #: 本轮实际使用的画像维度
    used_profile_dimensions: list[str] = field(default_factory=list)
    #: 是否走了降级路径
    degraded: bool = False
    #: 降级原因（模型不可用 / 超时 / schema 不合规 / 预算耗尽等），未降级为 None
    degrade_reason: Optional[str] = None
    #: 本轮模型 token 估算（启发式，不是计费口径）
    tokens_used: int = 0
    #: 错误信息摘要；成功时为 None
    error: Optional[str] = None


@dataclass
class PersonaBudget:
    """单次人格对话的模型调用预算与超时上限。"""

    #: 单次输入 token 上限（含 system、记忆、画像、历史消息）
    max_input_tokens: int = 4000
    #: 单次输出 token 上限
    max_output_tokens: int = 1024
    #: 单次模型调用超时（秒）
    timeout_seconds: int = 15
    #: 每分钟模型请求上限（限流用，超出返回 429）
    max_requests_per_minute: int = 20


@dataclass
class ValidationResult:
    """参数校验结果：合法 ok=True，非法带错误码与中文说明。"""

    ok: bool
    error_code: Optional[int] = None
    message: str = ""


# ---------------------------------------------------------------------------
# 校验（真可用；不触网、不查库）
# ---------------------------------------------------------------------------


def is_nonempty_str(value: Any) -> bool:
    """非空字符串判定。"""
    return isinstance(value, str) and value.strip() != ""


def _str_list_valid(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def validate_persona_request(req: PersonaRequest) -> ValidationResult:
    """校验 PersonaRequest。

    合法返回 ``ValidationResult(ok=True)``；非法返回对应错误码与定位说明。
    404（人格不存在）、403（越权）、409（会话冲突）、429（限流）在运行期
    由路由/执行层判定，不在本函数内抛出。
    """
    if not is_nonempty_str(req.persona_id):
        return ValidationResult(False, ERR_BAD_REQUEST, "persona_id 不能为空")
    if not is_nonempty_str(req.user_id):
        return ValidationResult(False, ERR_BAD_REQUEST, "user_id 不能为空")
    if not is_nonempty_str(req.message):
        return ValidationResult(False, ERR_BAD_REQUEST, "message 不能为空")
    if not is_nonempty_str(req.session_id):
        return ValidationResult(False, ERR_BAD_REQUEST, "session_id 不能为空")
    if not _str_list_valid(req.context_memory_ids):
        return ValidationResult(False, ERR_BAD_REQUEST, "context_memory_ids 必须是字符串列表")
    if not _str_list_valid(req.context_profile_dimensions):
        return ValidationResult(False, ERR_BAD_REQUEST, "context_profile_dimensions 必须是字符串列表")
    if not isinstance(req.metadata, dict):
        return ValidationResult(False, ERR_BAD_REQUEST, "metadata 必须是对象")
    return ValidationResult(True)


# ---------------------------------------------------------------------------
# 执行器（空实现：Day2 接线，当前不可被调用）
# ---------------------------------------------------------------------------


class PersonaEngine:
    """Persona 层执行器。

    契约固定的调用入口；实现完成前任何方法调用都 raise NotImplementedError，
    避免被误接线到现有代理上。
    """

    def respond(
        self,
        request: PersonaRequest,
        budget: Optional[PersonaBudget] = None,
    ) -> PersonaReply:
        """执行一轮人格对话；Day2 实现。"""
        raise NotImplementedError("Day2 实现")

    def list_personas(self) -> list[dict[str, Any]]:
        """列出可用人格；Day2 实现。"""
        raise NotImplementedError("Day2 实现")
