# -*- coding: utf-8 -*-
"""SIU 2.3 Studio · manifest 修改线（B 生成线）。

职责：
- 本地规则：加字段（带类型词 / 中文标签→英文 key）、删字段、改必填、改名；
- LLM 分支：调模型 → 解析校验，失败降级到本地规则 / 原 manifest 深拷贝；
- 版本号 patch 位 +1；``compute_diff`` 包装 A 线的 :func:`manifest_diff`。

约束：不调用真实模型；不外泄未校验对象；不改 A 线文件。
"""
from __future__ import annotations

import copy
import json
import re
from typing import Callable, Optional

from siu_studio.manifest import manifest_diff, validate_manifest
from siu_studio.generator import manifest_from_llm_text

_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")

# 本地修改规则 --------------------------------------------------------------- #

_ADD_RE = re.compile(
    r"(?:加(?:一个|一条|个)?|新增|添加)(?:字段|条目|一栏)?[：: ]*(.+)"
)
_DEL_RE = re.compile(r"(?:删掉|删除|去掉|移除)(?:字段|条目)?[：: ]*([^\s，,。、]+)")
_REQ_VERB_RE = re.compile(
    r"(?:把|将)?\s*([^\s，,。、]+?)\s*(?:改成|设为|作为|变为)\s*必填")
_REQ_PLAIN_RE = re.compile(r"([^\s，,。、]+?)\s*必填")
_RENAME_RE = re.compile(
    r"(?:把|将)?\s*([^\s，,。、]+?)\s*(?:改名为|更名为|改作|改为)\s*([^\s，,。、]+)")

_TYPE_WORDS = {
    "long_text": ("长文本", "长文"),
    "number": ("数字", "数值", "金额"),
    "date": ("日期", "时间点"),
    "bool": ("是否", "布尔", "勾选", "开关"),
}

# 常用中文标签 → 英文 key；未命中的标签继续用 field_<n>
_LABEL_KEY_MAP: dict[str, str] = {
    "笔记": "note",
    "备注": "remark",
    "标签": "tag",
    "评分": "score",
    "链接": "link",
    "地点": "place",
    "时长": "duration",
    "心情": "mood",
    "总结": "summary",
    "进度": "progress",
}

_TYPE_SEGMENT_WORDS: tuple[str, ...] = tuple(
    w for words in _TYPE_WORDS.values() for w in words
) + ("单选", "多选", "选项")


# --------------------------------------------------------------------------- #
# 版本号
# --------------------------------------------------------------------------- #

def bump_version(version: Optional[str]) -> str:
    """``x.y.z`` → ``x.y.(z+1)``；非法版本号回退到 ``0.1.0``。"""
    m = _VERSION_RE.match(str(version or "").strip())
    if not m:
        return "0.1.0"
    major, minor, patch = m.groups()
    return f"{major}.{minor}.{int(patch) + 1}"


# --------------------------------------------------------------------------- #
# 本地规则助手
# --------------------------------------------------------------------------- #

def _find_field(fields: list[dict], token: str) -> Optional[dict]:
    token = (token or "").strip()
    for f in fields:
        if f.get("label") == token or f.get("key") == token:
            return f
    return None


def _parse_field_type(hint: str) -> tuple[str, Optional[list[str]]]:
    h = hint or ""
    for ftype, words in _TYPE_WORDS.items():
        if any(w in h for w in words):
            return ftype, None
    if "单选" in h or "多选" in h or "选项" in h:
        opts = re.split(r"[,，、/]", h)
        opts = [o.replace("单选", "").replace("多选", "").replace("选项", "").strip()
                for o in opts]
        opts = [o for o in opts if o]
        return "enum", opts or ["选项1", "选项2"]
    return "text", None


def _resolve_key(label: str, used_keys: set[str]) -> str:
    """标签 → 英文 key；命中映射优先，冲突加数字后缀；未命中用 field_<n>。"""
    base = _LABEL_KEY_MAP.get(label)
    if base is None:
        n = 1
        while f"field_{n}" in used_keys:
            n += 1
        return f"field_{n}"
    if base not in used_keys:
        return base
    suffix = 2
    while f"{base}{suffix}" in used_keys:
        suffix += 1
    return f"{base}{suffix}"


def _split_add_field(tail: str) -> tuple[str, str]:
    """把「标签，类型词」/「标签（类型词）」拆成 (label, type_hint)。

    兼容全角/半角逗号、顿号、冒号、括号等分隔符，类型词不被误并入标签。
    """
    tail = re.sub(r"[（(]", "，", tail)
    tail = re.sub(r"[）)]", "，", tail)
    parts = [p.strip(" ：:，,、。")
             for p in re.split(r"[，,、；;：:/\n\r\t]+", tail) if p.strip()]
    label_parts: list[str] = []
    hint_parts: list[str] = []
    enum_mode = False
    for part in parts:
        if enum_mode:
            hint_parts.append(part)
            continue
        if any(w in part for w in _TYPE_SEGMENT_WORDS):
            enum_mode = any(tag in part for tag in ("单选", "多选", "选项"))
            hint_parts.append(part)
        else:
            label_parts.append(part)
    label = "".join(label_parts)
    if not label and parts:
        label = parts[0]
    return label, "，".join(hint_parts)


def _make_field(label: str, ftype: str, options: Optional[list[str]],
                used_keys: set[str]) -> dict:
    key = _resolve_key(label, used_keys)
    field: dict = {"key": key, "label": label[:20], "type": ftype,
                   "required": False}
    if ftype == "enum":
        field["options"] = list(options or [])
        field["default"] = field["options"][0]
    elif ftype == "number":
        field["default"] = 0
    elif ftype == "bool":
        field["default"] = False
    else:
        field["default"] = ""
        field["max_len"] = 500 if ftype == "long_text" else 200
    return field


def _sync_layout(manifest: dict) -> None:
    """让 layout 里 form/list 引用的字段与 schema.fields 保持一致（前端才渲染得出）。"""
    fields = manifest.get("schema", {}).get("fields", [])
    keys = [f["key"] for f in fields]
    for comp in manifest.get("layout", {}).get("components", []):
        if comp.get("type") in ("form", "list") and isinstance(comp.get("fields"), list):
            comp["fields"] = [k for k in comp["fields"] if k in keys]
            for k in keys:
                if k not in comp["fields"]:
                    comp["fields"].append(k)


def _apply_local_rules(manifest: dict, instruction: str) -> tuple[dict, bool]:
    """按本地规则改 manifest；返回 (manifest, 是否有改动)。"""
    fields = manifest["schema"]["fields"]
    changed = False

    # 1. 改必填
    m_req = _REQ_VERB_RE.search(instruction) or _REQ_PLAIN_RE.search(instruction)
    if m_req:
        target = m_req.group(1).strip("把 将：:")
        f = _find_field(fields, target)
        if f is not None:
            f["required"] = True
            changed = True

    # 2. 删字段
    m_del = _DEL_RE.search(instruction)
    if m_del:
        target = m_del.group(1).strip("字段：:")
        f = _find_field(fields, target)
        if f is not None:
            fields.remove(f)
            changed = True

    # 3. 加字段
    m_add = _ADD_RE.search(instruction)
    if m_add:
        label, hint = _split_add_field(m_add.group(1))
        if label:
            ftype, options = _parse_field_type(hint)
            used = {x["key"] for x in fields}
            fields.append(_make_field(label, ftype, options, used))
            changed = True

    # 4. 改名
    m_ren = _RENAME_RE.search(instruction)
    if m_ren:
        old = m_ren.group(1).strip("把 将：:")
        new = m_ren.group(2).strip("：:")
        if new not in ("必填", "可选"):
            f = _find_field(fields, old)
            if f is not None:
                f["label"] = new[:20]
                changed = True

    if changed:
        _sync_layout(manifest)
    return manifest, changed


# --------------------------------------------------------------------------- #
# Diff 包装（diff 从 schema 层导出）
# --------------------------------------------------------------------------- #

def compute_diff(old: dict, new: dict) -> list[dict]:
    """对比两份 manifest，返回增 / 删 / 改条目（委托 A 线 ``manifest_diff``）。"""
    return manifest_diff(old, new)


# --------------------------------------------------------------------------- #
# 对外 API
# --------------------------------------------------------------------------- #

def _revise_prompt(manifest: dict, instruction: str) -> str:
    return (
        "你是 SIU Studio 的模块修改器。基于下面的现有模块定义，按用户指令修改后"
        "只输出完整的 JSON 对象（不要解释）。修改必须保持字段 type 白名单、"
        "enum 带 options、layout 引用存在的字段。\n"
        f"现有模块：{json.dumps(manifest, ensure_ascii=False)}\n"
        f"用户指令：{instruction}\n"
    )


def revise_manifest(manifest: dict, instruction: str, *,
                    llm: Optional[Callable[[str], str]] = None) -> dict:
    """按指令修改 manifest。

    本地规则支持：加字段（带类型词）、删字段、改必填、改名；其余指令原样返回
    原 manifest 的深拷贝。LLM 分支失败时同样降级，不把非法 manifest 塞进系统。
    """
    base = copy.deepcopy(manifest)

    if callable(llm):
        prompt = _revise_prompt(base, instruction)
        for attempt in (1, 2):  # 首轮 + 一次重试，仍不行才走本地规则
            try:
                text = llm(prompt if attempt == 1 else
                           prompt + "\n上一次输出不是合法 JSON，请只输出一个 JSON 对象，不要解释。\n")
                parsed = manifest_from_llm_text(text)
                if parsed is not None:
                    parsed["version"] = bump_version(parsed.get("version"))
                    return parsed
            except Exception:  # noqa: BLE001
                continue

    revised, changed = _apply_local_rules(base, str(instruction or ""))
    if not changed:
        return base

    revised["version"] = bump_version(revised.get("version"))
    try:
        return validate_manifest(revised)
    except Exception:  # noqa: BLE001
        return copy.deepcopy(manifest)
