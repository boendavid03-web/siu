# -*- coding: utf-8 -*-
"""SIU 2.3 Studio · 自然语言 → manifest 生成线（B 生成线）。

职责：
- 模板关键词匹配（复用 :mod:`siu_studio.templates`）；
- 解析 / 校验模型输出的 JSON；
- 给了 ``llm`` 且首次产出未过校验时，**带错误原因自动重试恰好一次**，
  第二次仍失败才降级到模板 / 通用清单。

约束：不调用真实模型；``llm`` 只是可注入的 callable(prompt) -> str；
任何外泄对象都必须经过 ``validate_manifest``。
"""
from __future__ import annotations

import json
import re
from typing import Callable, Optional

from siu_studio.manifest import ManifestError, validate_manifest
from siu_studio.schema import (ALLOWED_ACTIONS, ALLOWED_BOARDS, ALLOWED_COMPONENTS,
                               ALLOWED_FIELD_TYPES, ALLOWED_KINDS, ALLOWED_TRIGGERS)
from siu_studio import templates


# --------------------------------------------------------------------------- #
# LLM 输出解析
# --------------------------------------------------------------------------- #

def _balanced_objects(text: str) -> list[str]:
    """扫描文本里所有括号平衡的 JSON 对象片段（字符串 / 转义感知）。"""
    objs: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        if text[i] != "{":
            i += 1
            continue
        depth = 0
        in_str = False
        esc = False
        j = i
        while j < n:
            c = text[j]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
            else:
                if c == '"':
                    in_str = True
                elif c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                    if depth == 0:
                        objs.append(text[i:j + 1])
                        break
            j += 1
        i = j + 1
    return objs


def manifest_from_llm_text(text: str) -> Optional[dict]:
    """从模型输出里抽 JSON：剥 ```json 围栏 → 第一个平衡对象 → parse → validate。

    任何异常（类型不符、JSON 损坏、校验失败）都返回 None，绝不抛异常。
    """
    manifest, _ = _parse_llm_output(text)
    return manifest


_KIND_ALIASES = {
    "module": "list", "registry": "list", "table": "list", "record": "list",
    "database": "list", "todo": "list", "checklist": "list", "ledger": "list",
    "log": "list", "tracker": "list", "cards": "cards",
}
_COMPONENT_ALIASES = {
    "table": "list", "grid": "list", "records": "list", "list_view": "list",
    "fields": "form", "input": "form", "inputs": "form",
    "heading": "section", "text": "section", "paragraph": "section",
    "chart": "chart_placeholder", "stats": "chart_placeholder",
}
_FIELD_ALIASES = {
    "string": "text", "str": "text", "textarea": "long_text", "text_area": "long_text",
    "int": "number", "integer": "number", "float": "number", "double": "number",
    "checkbox": "bool", "boolean": "bool", "select": "enum", "choice": "enum",
    "dropdown": "enum", "datetime": "date",
}


def _normalize_llm_manifest(data: dict) -> dict:
    """把模型常见的“近义词写法”收敛到白名单，避免因为叫法不同就整份作废。

    只做同义替换与不合法选项的丢弃，不编造字段内容。
    """
    if not isinstance(data, dict):
        return data
    out = dict(data)
    kind = str(out.get("kind") or "").strip().lower()
    out["kind"] = kind if kind in ALLOWED_KINDS else _KIND_ALIASES.get(kind, "list")
    board = str(out.get("board") or "").strip().lower()
    out["board"] = board if board in ALLOWED_BOARDS else "work"

    schema = out.get("schema")
    if isinstance(schema, dict):
        schema = dict(schema)
        fields = schema.get("fields")
        if isinstance(fields, list):
            fixed = []
            for f in fields:
                if not isinstance(f, dict):
                    continue
                f = dict(f)
                ftype = str(f.get("type") or "").strip().lower()
                f["type"] = ftype if ftype in ALLOWED_FIELD_TYPES else _FIELD_ALIASES.get(ftype, "text")
                fixed.append(f)
            schema["fields"] = fixed
        out["schema"] = schema

    layout = out.get("layout")
    if isinstance(layout, dict):
        comps = layout.get("components")
        if isinstance(comps, list):
            fixed_comps = []
            for c in comps:
                if not isinstance(c, dict):
                    continue
                c = dict(c)
                ctype = str(c.get("type") or "").strip().lower()
                c["type"] = ctype if ctype in ALLOWED_COMPONENTS else _COMPONENT_ALIASES.get(ctype)
                if c.get("type"):
                    fixed_comps.append(c)
            layout = dict(layout)
            layout["components"] = fixed_comps
            out["layout"] = layout

    workflows = out.get("workflows")
    if isinstance(workflows, list):
        kept = []
        for wf in workflows:
            if not isinstance(wf, dict):
                continue
            wf = dict(wf)
            action = wf.get("action")
            trigger = wf.get("trigger") or "manual"
            wf["trigger"] = trigger if trigger in ALLOWED_TRIGGERS else "manual"
            if action not in ALLOWED_ACTIONS:
                wf["action"] = "create_record" if wf.get("name") in ("create", None) else "none"
            kept.append(wf)
        out["workflows"] = kept
    return out


def _parse_llm_output(text: str) -> tuple[Optional[dict], list[str]]:
    """解析模型输出，返回 (过校验的 manifest 或 None, 错误原因列表)。"""
    if not isinstance(text, str) or not text.strip():
        return None, ["模型未返回文本"]

    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json|JSON)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```\s*$", "", cleaned)

    last_errors: list[str] = []
    for candidate in _balanced_objects(cleaned):
        try:
            data = json.loads(candidate)
        except Exception as exc:  # noqa: BLE001
            last_errors = ["JSON 解析失败：%s" % exc]
            continue
        if not isinstance(data, dict):
            last_errors = ["模型输出不是 JSON 对象"]
            continue
        try:
            return validate_manifest(_normalize_llm_manifest(data)), []
        except ManifestError as exc:
            last_errors = list(exc.errors or [])
            continue
    return None, last_errors or ["无法从模型输出中提取合法 manifest"]


# --------------------------------------------------------------------------- #
# Prompt 构造
# --------------------------------------------------------------------------- #

def _build_prompt(desc: str, kind_hint: Optional[str],
                 errors: Optional[list[str]] = None) -> str:
    prompt = (
        "你是 SIU Studio 的模块生成器。只输出一个 JSON 对象，不要输出多余文字或解释。"
        "对象必须包含：id(小写字母/数字/连字符, 2-40 字符)、name(1-20 字)、"
        'version("0.1.0")、kind、board(work/life)、'
        "schema{entity,label,fields[{key,label,type,required,...}]}、"
        "layout{components}、workflows、permissions。"
        "字段 type 只能是 text/long_text/number/bool/enum/date/time/entity_ref；"
        "enum 字段必须带 options 数组。\n"
        f"用户描述：{desc}\n"
    )
    if kind_hint:
        prompt += f"模块类型提示：{kind_hint}\n"
    if errors:
        prompt += "上一次产出未通过校验，请按以下原因修正后重新输出：\n"
        prompt += "".join(f"- {err}\n" for err in errors)
    return prompt


def _fallback(desc: str, kind_hint: Optional[str]) -> dict:
    """模板未命中时的兜底：通用清单 manifest（必须过校验）。"""
    matched = templates.match_template(desc)
    if matched is not None:
        return matched
    try:
        return templates.generic_manifest(desc, kind_hint=kind_hint)
    except Exception:  # noqa: BLE001
        return templates.generic_manifest("通用清单")


# --------------------------------------------------------------------------- #
# 对外 API
# --------------------------------------------------------------------------- #

def describe_to_manifest(description: str, *,
                        llm: Optional[Callable[[str], str]] = None,
                        kind_hint: Optional[str] = None) -> dict:
    """自然语言生成 manifest。

    - ``llm=None``：模板匹配 → 未命中走通用清单，绝不抛异常。
    - ``llm`` 给了：首次产出未过校验时带错误原因重试**恰好一次**；
      两次都失败 / 调用抛异常，才降级到模板 / 通用清单。
    """
    desc = str(description or "").strip()

    if callable(llm):
        errors: list[str] = []
        for _attempt in (1, 2):  # 首轮 + 恰好一次重试
            try:
                text = llm(_build_prompt(desc, kind_hint, errors))
            except Exception:  # noqa: BLE001
                errors = ["模型调用异常，未返回内容"]
                continue
            parsed, errors = _parse_llm_output(text)
            if parsed is not None:
                return parsed

    return _fallback(desc, kind_hint)
