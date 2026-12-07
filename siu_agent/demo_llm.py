# -*- coding: utf-8 -*-
"""演示用假模型。

Alpha 线今晚只要求"能演"，所以 persona / runtime 的模型调用统一走这个本地假模型：
它**不联网、不花钱**，只把 prompt 里的信息按固定规则拼成一段可读文本。
生产路径会把真正的 callable 注入进来（见 PERSONA_CONTRACT §4），这里只是演示替身。

判定"是谁在说话"的方式：从 prompt 里找人格名（personas.json 的 name），找不到就用通用口吻。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

_PERSONAS_PATH = Path(__file__).resolve().parent.parent / "personas.json"

# 每个人格的演示口吻（短句，能看出差异即可）
_TONE: dict[str, str] = {
    "布阵": "先定框架：目标、约束、可验证的下一步。",
    "拆解": "先把这个问题拆成三块，再看哪一块证据最足。",
    "督办": "排成三步：今天先完成第一步，后两步看结果再定期限。",
    "机锋": "换个反面看：如果这条路走不通，最先暴露的会是哪一环？",
    "台账": "已发生的是这三条；其余是推断，需要再核对。",
    "守夜": "先把今晚睡够，明天再处理那件事；建议只走一小步。",
    "落地": "情绪一句带过；下一步是现在先做五分钟，做完再看。",
    "拆机": "参数是这两个，先按这个试，不行再换。",
    "共感": "你说的这种反复，好像不止出现一次；先不急着给建议。",
    "留白": "说不清也没关系，把你刚说的那个词再展开一点就好。",
}

_MAX_ECHO = 40


def _names() -> dict[str, str]:
    try:
        data = json.loads(_PERSONAS_PATH.read_text(encoding="utf-8"))
        return {str(t.get("name", "")): str(t.get("id", "")) for t in data.get("types", [])}
    except (OSError, json.JSONDecodeError):
        return {}


def _echo(question: str) -> str:
    q = question.strip().replace("\n", " ")
    return q[: _MAX_ECHO] + ("…" if len(q) > _MAX_ECHO else "")


def demo_llm(prompt: str, **kwargs: Any) -> str:
    """假模型入口：签名兼容 LlmCallable = Callable[..., str]。"""
    text = str(prompt or "")

    # 综合段优先判定：它的 prompt 里也会出现人格名，必须先拦住
    if "综合" in text or "synthesis" in text.lower():
        return "综合两方：一方给框架，一方给拆解；先按框架定顺序，再用拆解补证据。"

    for name in _names() or _TONE.keys():
        if name and name in text:
            tone = _TONE.get(name, "先把问题说清楚，再给一步可执行的动作。")
            return f"{tone}（针对「{_extract_question(text)}」）"

    return f"先给结论：这件事可分三步推进（针对「{_extract_question(text)}」）。"


def _extract_question(text: str) -> str:
    """从 prompt 里抠出用户问题，找不到就回退成 prompt 首行。"""
    m = re.search(r"(?:问题|用户问题|question)[:：]\s*(.+)", text)
    raw = m.group(1) if m else text.strip().splitlines()[0] if text.strip() else ""
    return _echo(raw)


def make_demo_llm() -> Callable[..., str]:
    """给路由层注入用；每次返回同一个无状态 callable。"""
    return demo_llm
