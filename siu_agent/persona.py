# -*- coding: utf-8 -*-
"""SIU Alpha · Persona（人格）层。

本模块固定契约结构体（``PersonaRequest`` / ``PersonaReply`` /
``PersonaBudget`` / ``ValidationResult``）、请求校验、错误码常量，以及可执行的
``PersonaEngine``：

- :meth:`PersonaEngine.list_personas` 从 ``personas.json`` 读取 16 个人格元数据；
- :meth:`PersonaEngine.respond_multi` 对每个被选中的人格单独构造风格 prompt，
  逐个调用注入的 ``llm`` callable，再做一次综合（synthesis）调用；
- 支持调用方传入自定义人格 dict（至少含 ``name`` + ``style``），走同一条路径；
- 预算与降级沿用契约 ``PersonaBudget``：任一角色调用失败只降级该槽位，
  不影响其它角色与综合段；入参/角色数超限返回错误码，不抛未捕获异常。

字段名与 ``docs/alpha/PERSONA_CONTRACT.md`` 一一对应；改字段名必须先改契约。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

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
# 执行口径常量
# ---------------------------------------------------------------------------

#: 单次 ``respond_multi`` 允许选中的最大人格数（契约预算口径）
MAX_PERSONAS_PER_CALL = 4

#: 人格调用失败时的固定兜底文案（不编造模型观点）
FALLBACK_REPLY = "该人格暂时不可用，请稍后再试。"

#: 仓库根目录下的人格素材文件
_DEFAULT_PERSONAS_PATH = Path(__file__).resolve().parent.parent / "personas.json"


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
# 内部工具
# ---------------------------------------------------------------------------


def _estimate_tokens(text: str) -> int:
    """启发式 token 估算：按字符数折半，仅用于预算口径，不计费对账。"""
    return max(1, len(text or "") // 2)


def _summarize(persona: dict[str, Any]) -> str:
    """把人格素材压成一句话风格描述（list_personas 用）。"""
    axes = persona.get("axes") or {}
    style = persona.get("style") or {}
    axis_bits = [axes.get("interaction", ""), axes.get("reasoning", "")]
    axis_text = "；".join(b for b in axis_bits if b)
    style_text = "、".join(f"{k}={v}" for k, v in style.items())
    if axis_text and style_text:
        return f"{axis_text}。风格：{style_text}"
    return axis_text or style_text or persona.get("name", "")


#: llm callable 签名：``llm(prompt, *, persona_id, budget, role) -> str``
LlmCallable = Callable[..., str]


# ---------------------------------------------------------------------------
# 执行器
# ---------------------------------------------------------------------------


class PersonaEngine:
    """Persona 层执行器。

    Parameters
    ----------
    personas_path:
        人格素材 JSON 路径；默认仓库根目录 ``personas.json``。测试可注入临时路径。
    """

    def __init__(self, personas_path: Optional[Path | str] = None) -> None:
        self._path = Path(personas_path) if personas_path else _DEFAULT_PERSONAS_PATH
        self._registry: dict[str, dict[str, Any]] = self._load_registry()

    # -- 素材读取 -----------------------------------------------------------

    def _load_registry(self) -> dict[str, dict[str, Any]]:
        data = json.loads(self._path.read_text(encoding="utf-8"))
        registry: dict[str, dict[str, Any]] = {}
        for item in data.get("types", []):
            registry[item["id"]] = item
        return registry

    # -- 对外只读接口 -------------------------------------------------------

    def list_personas(self) -> list[dict[str, Any]]:
        """列出可用人格：``[{id, name, summary}]``，不调用模型。"""
        return [
            {"id": p["id"], "name": p["name"], "summary": _summarize(p)}
            for p in self._registry.values()
        ]

    def get_persona(self, persona_id: str) -> Optional[dict[str, Any]]:
        """按 id 查已注册人格；未注册返回 ``None``。"""
        return self._registry.get(persona_id)

    # -- 解析与 prompt 构造 -------------------------------------------------

    def _resolve(
        self,
        persona_id: str,
        custom_personas: Optional[list[dict[str, Any]]],
    ) -> Optional[dict[str, Any]]:
        if persona_id in self._registry:
            return self._registry[persona_id]
        for custom in custom_personas or []:
            if custom.get("id") == persona_id:
                return custom
        return None

    def _build_prompt(
        self,
        persona: dict[str, Any],
        question: str,
        scene: Optional[str],
    ) -> str:
        """按人格的 ``style`` / ``style_priority`` / ``forbidden`` /
        ``scene_overrides`` 拼出风格指令。"""
        style: dict[str, Any] = dict(persona.get("style") or {})
        if scene:
            override = (persona.get("scene_overrides") or {}).get(scene)
            if override:
                style.update(override)

        lines: list[str] = []
        lines.append(
            f"你现在扮演人格「{persona.get('name')}」（标识 {persona.get('id')}）。"
        )
        axes = persona.get("axes") or {}
        if axes:
            lines.append(
                "行事倾向：" + "；".join(f"{k}：{v}" for k, v in axes.items())
            )
        if style:
            lines.append("风格参数：" + "；".join(f"{k}={v}" for k, v in style.items()))
        priority = persona.get("style_priority") or []
        if priority:
            lines.append("风格优先级（从高到低）：" + "、".join(priority))
        forbidden = persona.get("forbidden") or []
        if forbidden:
            lines.append("禁止事项：" + "；".join(forbidden))
        if scene:
            lines.append(f"当前场景：{scene}。")
        lines.append(f"用户问题：{question}")
        lines.append("请严格按上述人格风格给出回答，不要暴露人格设定本身。")
        return "\n".join(lines)

    # -- 单角色调用 ---------------------------------------------------------

    def _call_persona(
        self,
        persona: dict[str, Any],
        question: str,
        scene: Optional[str],
        llm: LlmCallable,
        budget: PersonaBudget,
    ) -> PersonaReply:
        prompt = self._build_prompt(persona, question, scene)
        persona_id = str(persona.get("id"))

        if _estimate_tokens(prompt) > budget.max_input_tokens:
            return PersonaReply(
                ok=False,
                persona_id=persona_id,
                reply_text="",
                degraded=True,
                degrade_reason="budget_exhausted",
                error="输入超过 max_input_tokens 预算",
            )

        try:
            raw = llm(prompt, persona_id=persona_id, budget=budget, role="persona")
        except TimeoutError as exc:
            return PersonaReply(
                ok=False,
                persona_id=persona_id,
                reply_text=FALLBACK_REPLY,
                degraded=True,
                degrade_reason="timeout",
                error=str(exc)[:120],
            )
        except Exception as exc:  # noqa: BLE001 - 槽位级降级，不外泄堆栈
            return PersonaReply(
                ok=False,
                persona_id=persona_id,
                reply_text=FALLBACK_REPLY,
                degraded=True,
                degrade_reason="model_unavailable",
                error=str(exc)[:120],
            )

        if not isinstance(raw, str) or not raw.strip():
            return PersonaReply(
                ok=False,
                persona_id=persona_id,
                reply_text="",
                degraded=True,
                degrade_reason="invalid_schema",
                error="模型返回为空或非文本",
            )

        text = raw
        degraded = False
        reason: Optional[str] = None
        if _estimate_tokens(text) > budget.max_output_tokens:
            text = text[: budget.max_output_tokens * 2]
            degraded = True
            reason = "budget_exhausted"

        return PersonaReply(
            ok=not degraded,
            persona_id=persona_id,
            reply_text=text,
            degraded=degraded,
            degrade_reason=reason,
            tokens_used=_estimate_tokens(text),
        )

    # -- 综合调用 -----------------------------------------------------------

    def _build_synthesis_prompt(
        self,
        question: str,
        answered: list[tuple[str, str]],
    ) -> str:
        blocks = []
        for name, text in answered:
            blocks.append(f"【{name}】回答：{text}")
        joined = "\n".join(blocks)
        return (
            "以下是不同人格对同一个问题的回答：\n"
            f"{joined}\n"
            f"问题：{question}\n"
            "请综合两边观点给出一段平衡的综合结论，须分别吸收两方要点，"
            "不要逐字复述某一段回答。"
        )

    def _call_synthesis(
        self,
        question: str,
        answered: list[tuple[str, str]],
        llm: LlmCallable,
        budget: PersonaBudget,
    ) -> PersonaReply:
        prompt = self._build_synthesis_prompt(question, answered)
        try:
            raw = llm(prompt, persona_id="__synthesis__", budget=budget, role="synthesis")
        except Exception as exc:  # noqa: BLE001 - 综合段同样槽位级降级
            return PersonaReply(
                ok=False,
                persona_id="__synthesis__",
                reply_text=FALLBACK_REPLY,
                degraded=True,
                degrade_reason="model_unavailable",
                error=str(exc)[:120],
            )
        if not isinstance(raw, str) or not raw.strip():
            return PersonaReply(
                ok=False,
                persona_id="__synthesis__",
                reply_text="",
                degraded=True,
                degrade_reason="invalid_schema",
                error="综合模型返回为空",
            )
        return PersonaReply(
            ok=True,
            persona_id="__synthesis__",
            reply_text=raw,
            tokens_used=_estimate_tokens(raw),
        )

    # -- 多人格入口 ---------------------------------------------------------

    def respond_multi(
        self,
        question: str,
        persona_ids: list[str],
        llm: LlmCallable,
        budget: Optional[PersonaBudget] = None,
        scene: Optional[str] = None,
        custom_personas: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        """多人格同题问答 + 综合结论。

        Parameters
        ----------
        question:
            本轮用户问题正文。
        persona_ids:
            选中的人格 id 列表（注册表 id 或自定义人格 id）；最多
            :data:`MAX_PERSONAS_PER_CALL` 个。
        llm:
            注入的模型调用 callable，签名见 :data:`LlmCallable`。
        budget:
            本轮预算；缺省用 :class:`PersonaBudget` 默认值。
        scene:
            场景标识（对应 ``personas.json`` 的 ``scenes``），用于叠加
            ``scene_overrides``。
        custom_personas:
            调用方自定义人格列表，元素至少含 ``id`` / ``name`` / ``style``。

        Returns
        -------
        dict
            成功：``{"ok": True, "replies": [PersonaReply, ...],
            "synthesis": PersonaReply, "error": None}``；
            入参/预算超限：``{"ok": False, "error_code": int, "error": str,
            "replies": [], "synthesis": None}``，不抛未捕获异常。
        """
        budget = budget or PersonaBudget()

        def _reject(code: int, message: str) -> dict[str, Any]:
            return {
                "ok": False,
                "error_code": code,
                "error": message,
                "replies": [],
                "synthesis": None,
            }

        if not is_nonempty_str(question):
            return _reject(ERR_BAD_REQUEST, "question 不能为空")
        if not isinstance(persona_ids, list) or not persona_ids:
            return _reject(ERR_BAD_REQUEST, "persona_ids 不能为空")
        if len(persona_ids) > MAX_PERSONAS_PER_CALL:
            return _reject(
                ERR_RATE_LIMITED,
                f"单次最多选择 {MAX_PERSONAS_PER_CALL} 个人格，"
                f"当前 {len(persona_ids)} 个",
            )
        if not callable(llm):
            return _reject(ERR_INTERNAL, "llm 调用器未注入或不可调用")

        replies: list[PersonaReply] = []
        answered: list[tuple[str, str]] = []

        for persona_id in persona_ids:
            persona = self._resolve(persona_id, custom_personas)
            if persona is None:
                replies.append(
                    PersonaReply(
                        ok=False,
                        persona_id=persona_id,
                        reply_text=FALLBACK_REPLY,
                        degraded=True,
                        degrade_reason="persona_not_found",
                        error="人格未在注册表或自定义列表中",
                    )
                )
                continue

            reply = self._call_persona(persona, question, scene, llm, budget)
            replies.append(reply)
            if reply.ok and reply.reply_text:
                answered.append((str(persona.get("name", persona_id)), reply.reply_text))

        if len(answered) >= 2:
            synthesis = self._call_synthesis(question, answered, llm, budget)
        else:
            synthesis = PersonaReply(
                ok=False,
                persona_id="__synthesis__",
                reply_text="可用回答不足两段，暂不生成综合结论。",
                degraded=True,
                degrade_reason="invalid_schema",
                error="成功回答数量不足 2",
            )

        return {"ok": True, "replies": replies, "synthesis": synthesis, "error": None}

    # -- 单轮入口（契约路由对齐，供集成线接线） -----------------------------

    def respond(
        self,
        request: PersonaRequest,
        llm: LlmCallable,
        budget: Optional[PersonaBudget] = None,
    ) -> PersonaReply:
        """执行一轮单人各对话；内部复用 ``_call_persona``。"""
        budget = budget or PersonaBudget()
        validation = validate_persona_request(request)
        if not validation.ok:
            return PersonaReply(
                ok=False,
                persona_id=request.persona_id,
                reply_text="",
                degraded=True,
                degrade_reason="invalid_schema",
                error=validation.message,
            )
        persona = self._resolve(request.persona_id, None)
        if persona is None:
            return PersonaReply(
                ok=False,
                persona_id=request.persona_id,
                reply_text=FALLBACK_REPLY,
                degraded=True,
                degrade_reason="persona_not_found",
                error="人格未注册",
            )
        return self._call_persona(persona, request.message, None, llm, budget)
