# -*- coding: utf-8 -*-
"""SIU 2.3 Studio · manifest 校验器本体（冻结契约 §1）。

本模块只做声明式校验与规范化，不执行任何用户内容，不做隐式类型转换。
`siu_studio/manifest.py` 是本模块的薄转发层，老导入路径保持可用。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

MANIFEST_VERSION = 1

# §1.2 字段类型白名单
ALLOWED_FIELD_TYPES: set[str] = {
    "text", "long_text", "number", "bool",
    "enum", "date", "time", "entity_ref",
}
ALLOWED_COMPONENTS: set[str] = {
    "section", "list", "card", "form",
    "detail", "timeline", "chart_placeholder",
}
ALLOWED_KINDS: set[str] = {"list", "form", "cards", "timeline", "note"}
ALLOWED_BOARDS: set[str] = {"work", "life"}
ALLOWED_TRIGGERS: set[str] = {"manual", "after_chat", "scheduled"}
ALLOWED_ACTIONS: set[str] = {"create_record", "list_records", "none"}

# §1.6-6 任意层级出现即拒绝的键
FORBIDDEN_KEYS: set[str] = {
    "user_id", "uid", "owner", "role",
    "eval", "exec", "script", "html",
    "style", "onclick", "code", "shell", "cmd",
}

_ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(r"^\d{2}:\d{2}$")

# §1.6-7 序列化后总大小上限：64KB
MAX_MANIFEST_BYTES = 64 * 1024

# §1.1 icon 默认值与长度上限
DEFAULT_ICON = "▦"
MAX_ICON_LEN = 4


class ManifestError(ValueError):
    """模块 / 记录不合法。

    - code: 固定 "manifest_invalid"
    - errors: 人类可读的逐条错误（中文）
    - fields: 字段级错误 {field_key: 文案}，供路由层回传 field_errors
    """

    code: str = "manifest_invalid"

    def __init__(self, message: str = "", errors: list[str] | None = None,
                 fields: dict[str, str] | None = None) -> None:
        super().__init__(message)
        if errors:
            self.errors: list[str] = list(errors)
        elif message:
            self.errors = [message]
        else:
            self.errors = []
        self.fields: dict[str, str] = dict(fields or {})


# ---------------------------------------------------------------- 内部工具

def _default_layout(fields: list[dict], entity: str, label: str) -> dict:
    """layout 缺省由 fields 自动生成（section + form + list）。"""
    keys = [f.get("key", "") for f in fields if isinstance(f, dict)]
    return {
        "components": [
            {"type": "section", "title": "录入"},
            {"type": "form", "entity": entity, "fields": keys,
             "submit_label": "添加" + label},
            {"type": "section", "title": label + "列表"},
            {"type": "list", "entity": entity, "fields": keys,
             "empty_text": "还没有内容"},
        ]
    }


def _scan_forbidden(node: Any, path: str, errors: list[str]) -> None:
    """递归扫描任意层级的禁词键。"""
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(key, str) and key in FORBIDDEN_KEYS:
                errors.append("出现禁词键 “%s”（位于 %s）" % (key, path))
            _scan_forbidden(value, "%s.%s" % (path, key), errors)
    elif isinstance(node, list):
        for idx, value in enumerate(node):
            _scan_forbidden(value, "%s[%d]" % (path, idx), errors)


# ---------------------------------------------------------------- manifest 校验

def validate_manifest(raw: dict) -> dict:
    """校验并规范化 manifest；不合法时抛 ManifestError（errors 含中文原因）。"""
    errors: list[str] = []

    if not isinstance(raw, dict):
        raise ManifestError("模块定义必须是对象（dict）",
                            errors=["模块定义必须是对象（dict），收到 %s" % type(raw).__name__])

    data: dict[str, Any] = dict(raw)

    # ---- 必填项 presence 检查 ----
    for required in ("id", "name", "version", "kind", "schema"):
        if required not in data or data[required] is None:
            errors.append("缺少必填项：%s" % required)

    # ---- 标量字段校验 + 默认值填充 ----
    mid = data.get("id")
    if isinstance(mid, str):
        if not _ID_RE.match(mid):
            errors.append("id 非法：%r（须为 ^[a-z][a-z0-9-]{1,39}$）" % mid)
    elif "id" in data:
        errors.append("id 必须是字符串")

    name = data.get("name")
    if isinstance(name, str):
        if not (1 <= len(name.strip()) <= 20):
            errors.append("name 长度须为 1–20 字（当前 %d）" % len(name.strip()))
    elif "name" in data:
        errors.append("name 必须是字符串")

    version = data.get("version")
    if isinstance(version, str):
        if not _VERSION_RE.match(version):
            errors.append("version 非法：%r（须为 x.y.z）" % version)
    elif "version" in data:
        errors.append("version 必须是字符串")

    kind = data.get("kind")
    if kind is not None and kind not in ALLOWED_KINDS:
        errors.append("kind 不在白名单：%r（可选 %s）" % (kind, sorted(ALLOWED_KINDS)))

    # ---- §1.1 icon：可选，默认 "▦"，长度 1–4 ----
    icon = data.get("icon")
    if icon is None:
        data["icon"] = DEFAULT_ICON
    elif not isinstance(icon, str):
        errors.append("icon 必须是字符串")
    elif not (1 <= len(icon) <= MAX_ICON_LEN):
        errors.append("icon 长度须为 1–%d（当前 %d）" % (MAX_ICON_LEN, len(icon)))

    data["schema_version"] = MANIFEST_VERSION
    data.setdefault("board", "work")
    data.setdefault("author", "user")
    data.setdefault("description", "")
    data.setdefault("min_siu_version", "2.3.0")

    if data["board"] not in ALLOWED_BOARDS:
        errors.append("board 不在白名单：%r" % data["board"])
    if not isinstance(data["description"], str):
        errors.append("description 必须是字符串")
    if not isinstance(data["author"], str):
        errors.append("author 必须是字符串")

    # ---- schema / fields ----
    schema = data.get("schema")
    entity = ""
    label = ""
    fields: list[dict] = []
    if not isinstance(schema, dict):
        errors.append("schema 必须是对象（dict）")
        schema = {}
    else:
        entity = str(schema.get("entity") or "")
        label = str(schema.get("label") or "")
        raw_fields = schema.get("fields")
        if not isinstance(raw_fields, list) or not raw_fields:
            errors.append("schema.fields 至少包含 1 个字段")
            raw_fields = []
        seen_keys: set[str] = set()
        for idx, field in enumerate(raw_fields):
            if not isinstance(field, dict):
                errors.append("fields[%d] 必须是对象" % idx)
                continue
            fkey = field.get("key")
            if not isinstance(fkey, str) or not _KEY_RE.match(fkey):
                errors.append("fields[%d] 的 key 非法：%r（须 ^[a-z][a-z0-9_]{0,31}$）"
                              % (idx, fkey))
            elif fkey in seen_keys:
                errors.append("字段 key 重复：%r" % fkey)
            else:
                seen_keys.add(fkey)

            ftype = field.get("type")
            if ftype not in ALLOWED_FIELD_TYPES:
                errors.append("字段 %r 的 type 不在白名单：%r" % (fkey, ftype))

            if ftype == "enum":
                options = field.get("options")
                if not isinstance(options, list) or not options:
                    errors.append("enum 字段 %r 必须提供非空 options" % fkey)

            if ftype == "number":
                lo, hi = field.get("lo"), field.get("hi")
                if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) \
                        and not isinstance(lo, bool) and not isinstance(hi, bool) \
                        and lo > hi:
                    errors.append("number 字段 %r 的下界 lo 大于上界 hi（%s > %s）"
                                  % (fkey, lo, hi))

            if ftype in ("text", "long_text"):
                max_len = field.get("max_len")
                if max_len is not None and (not isinstance(max_len, int)
                                            or isinstance(max_len, bool)
                                            or max_len <= 0):
                    errors.append("text 字段 %r 的 max_len 必须为正整数" % fkey)

            fields.append(field)

    # ---- layout（缺省自动生成）----
    layout = data.get("layout")
    if layout is None:
        layout = _default_layout(fields, entity or "item", label or "内容")
        data["layout"] = layout
    if not isinstance(layout, dict):
        errors.append("layout 必须是对象（dict）")
        layout = {}

    valid_keys = {f.get("key") for f in fields if isinstance(f, dict)}
    components = layout.get("components")
    if not isinstance(components, list):
        errors.append("layout.components 必须是数组")
        components = []
    for idx, comp in enumerate(components):
        if not isinstance(comp, dict):
            errors.append("components[%d] 必须是对象" % idx)
            continue
        ctype = comp.get("type")
        if ctype not in ALLOWED_COMPONENTS:
            errors.append("组件 %d 的 type 不在白名单：%r" % (idx, ctype))
        comp_entity = comp.get("entity")
        if comp_entity is not None and entity and comp_entity != entity:
            errors.append("组件 %r 引用了不存在的实体：%r（应为 %r）"
                          % (ctype, comp_entity, entity))
        comp_fields = comp.get("fields")
        if comp_fields is not None:
            if not isinstance(comp_fields, list):
                errors.append("组件 %r 的 fields 必须是数组" % ctype)
            else:
                for ref in comp_fields:
                    if ref not in valid_keys:
                        errors.append("组件 %r 引用了不存在的字段：%r" % (ctype, ref))

    # ---- workflows（缺省值）----
    workflows = data.get("workflows")
    if workflows is None:
        workflows = [{"trigger": "manual", "name": "create",
                      "action": "create_record"}]
        data["workflows"] = workflows
    if not isinstance(workflows, list):
        errors.append("workflows 必须是数组")
        workflows = []
    for idx, wf in enumerate(workflows):
        if not isinstance(wf, dict):
            errors.append("workflows[%d] 必须是对象" % idx)
            continue
        if wf.get("trigger") not in ALLOWED_TRIGGERS:
            errors.append("workflows[%d] 的 trigger 不在白名单：%r"
                          % (idx, wf.get("trigger")))
        if wf.get("action") not in ALLOWED_ACTIONS:
            errors.append("workflows[%d] 的 action 不在白名单：%r"
                          % (idx, wf.get("action")))
        wf_entity = wf.get("entity")
        if wf_entity is not None and entity and wf_entity != entity:
            errors.append("workflows[%d] 引用了不存在的实体：%r" % (idx, wf_entity))

    # ---- permissions（缺省全 false + network=none）----
    raw_perms = data.get("permissions")
    if not isinstance(raw_perms, dict):
        raw_perms = {}
    raw_read = raw_perms.get("read") if isinstance(raw_perms.get("read"), dict) else {}
    raw_write = raw_perms.get("write") if isinstance(raw_perms.get("write"), dict) else {}
    tools = raw_perms.get("tools") or []
    network = raw_perms.get("network", "none")
    permissions = {
        "read": {
            "own_data": bool(raw_read.get("own_data", True)),
            "memory": bool(raw_read.get("memory", False)),
            "profile": bool(raw_read.get("profile", False)),
            "local_files": bool(raw_read.get("local_files", False)),
        },
        "write": {"own_data": bool(raw_write.get("own_data", True))},
        "tools": list(tools) if isinstance(tools, list) else [],
        "network": network,
    }
    data["permissions"] = permissions

    if network != "none":
        errors.append("permissions.network 必须为 \"none\"（当前 %r）" % network)
    if permissions["tools"]:
        errors.append("permissions.tools 必须为空（当前 %d 项）" % len(permissions["tools"]))

    # ---- §1.6-6 禁词递归扫描 ----
    _scan_forbidden(data, "$", errors)

    # ---- §1.6-7 体积上限 ----
    try:
        serialized = json.dumps(data, ensure_ascii=False,
                                 separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError) as exc:
        errors.append("manifest 无法序列化为 JSON：%s" % exc)
        serialized = b""
    if len(serialized) > MAX_MANIFEST_BYTES:
        errors.append("manifest 序列化体积 %d 字节，超过 64KB 上限" % len(serialized))

    if errors:
        raise ManifestError("模块定义不合法", errors=errors)

    return data


# ---------------------------------------------------------------- record 校验

def validate_record(manifest: dict, data: dict, *,
                     partial: bool = False) -> tuple[dict, dict]:
    """校验一条记录。

    返回 (清洗后的 data, {field_key: 错误文案})；errors 非空表示不合法。
    未知字段静默丢弃；不做隐式类型转换。
    """
    errors: dict[str, str] = {}
    cleaned: dict[str, Any] = {}

    if not isinstance(manifest, dict):
        manifest = {}
    schema = manifest.get("schema")
    fields = schema.get("fields") if isinstance(schema, dict) else None
    if not isinstance(fields, list):
        fields = []
    if not isinstance(data, dict):
        data = {}

    field_map: dict[str, dict] = {}
    for field in fields:
        if isinstance(field, dict) and isinstance(field.get("key"), str):
            field_map[field["key"]] = field

    for fkey, field in field_map.items():
        present = fkey in data
        if not present:
            if partial:
                continue  # 增量合并：只校验出现的字段
            if field.get("required"):
                errors[fkey] = "必填项缺失"
                continue
            default = field.get("default")
            if default is not None:
                cleaned[fkey] = default
            continue

        value = data[fkey]
        ftype = field.get("type")
        ok = True

        if ftype in ("text", "long_text"):
            if not isinstance(value, str):
                errors[fkey] = "类型应为文本"
                ok = False
            else:
                text = value.strip()
                max_len = field.get("max_len")
                if isinstance(max_len, int) and not isinstance(max_len, bool) \
                        and len(text) > max_len:
                    errors[fkey] = "文本长度超过上限 %d 字" % max_len
                    ok = False
                else:
                    cleaned[fkey] = text

        elif ftype == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                errors[fkey] = "类型应为数字"
                ok = False
            else:
                lo, hi = field.get("lo"), field.get("hi")
                if isinstance(lo, (int, float)) and value < lo:
                    errors[fkey] = "数字小于下界 %s" % lo
                    ok = False
                elif isinstance(hi, (int, float)) and value > hi:
                    errors[fkey] = "数字大于上界 %s" % hi
                    ok = False
                else:
                    cleaned[fkey] = value

        elif ftype == "bool":
            if not isinstance(value, bool):
                errors[fkey] = "类型应为真布尔值"
                ok = False
            else:
                cleaned[fkey] = value

        elif ftype == "enum":
            options = field.get("options") or []
            if not isinstance(value, str) or value not in options:
                errors[fkey] = "取值不在选项内：%r" % (value,)
                ok = False
            else:
                cleaned[fkey] = value

        elif ftype == "date":
            if not isinstance(value, str) or not _DATE_RE.match(value):
                errors[fkey] = "日期格式应为 YYYY-MM-DD"
                ok = False
            else:
                try:
                    datetime.strptime(value, "%Y-%m-%d")
                    cleaned[fkey] = value
                except ValueError:
                    errors[fkey] = "日期不是合法日历日期：%r" % value
                    ok = False

        elif ftype == "time":
            if not isinstance(value, str) or not _TIME_RE.match(value):
                errors[fkey] = "时间格式应为 HH:MM"
                ok = False
            else:
                hour, minute = int(value[:2]), int(value[3:])
                if not (0 <= hour <= 23 and 0 <= minute <= 59):
                    errors[fkey] = "时间超出合法范围：%r" % value
                    ok = False
                else:
                    cleaned[fkey] = value

        elif ftype == "entity_ref":
            if not isinstance(value, str) or not value.strip():
                errors[fkey] = "引用必须是非空字符串"
                ok = False
            else:
                cleaned[fkey] = value.strip()
        else:
            cleaned[fkey] = value

        if not ok:
            cleaned.pop(fkey, None)

    return cleaned, errors


# ---------------------------------------------------------------- manifest 差异

def manifest_diff(old: dict, new: dict) -> list[dict]:
    """对比两份规范化 manifest，返回增 / 删 / 改条目。

    条目：{"path": "schema.fields.status", "kind": "add|remove|change", "label": "…"}
    """
    diffs: list[dict] = []
    old = old if isinstance(old, dict) else {}
    new = new if isinstance(new, dict) else {}

    for scalar in ("name", "version", "description", "kind", "board", "icon"):
        if old.get(scalar) != new.get(scalar):
            diffs.append({
                "path": scalar,
                "kind": "change",
                "label": "模块 %s：%r → %r" % (scalar, old.get(scalar), new.get(scalar)),
            })

    def _fields(doc: dict) -> dict[str, dict]:
        schema = doc.get("schema")
        if not isinstance(schema, dict):
            return {}
        result = {}
        for f in schema.get("fields") or []:
            if isinstance(f, dict) and isinstance(f.get("key"), str):
                result[f["key"]] = f
        return result

    old_fields = _fields(old)
    new_fields = _fields(new)

    for key in sorted(set(new_fields) - set(old_fields)):
        diffs.append({"path": "schema.fields.%s" % key, "kind": "add",
                      "label": "新增字段 %s" % key})
    for key in sorted(set(old_fields) - set(new_fields)):
        diffs.append({"path": "schema.fields.%s" % key, "kind": "remove",
                      "label": "删除字段 %s" % key})
    for key in sorted(set(old_fields) & set(new_fields)):
        of, nf = old_fields[key], new_fields[key]
        for attr in ("type", "label", "required", "options", "max_len"):
            if of.get(attr) != nf.get(attr):
                diffs.append({
                    "path": "schema.fields.%s" % key,
                    "kind": "change",
                    "label": "字段 %s 的 %s 修改" % (key, attr),
                })
                break

    return diffs
