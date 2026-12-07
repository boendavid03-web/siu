# -*- coding: utf-8 -*-
"""SIU 2.3 Studio · 内置模块模板与自然语言关键词匹配（B 生成线）。

本模块只产出「符合 CONTRACT §2 规范」的原始 dict；最终是否合法由
``siu_studio.manifest.validate_manifest`` 裁定，本文件不复制校验逻辑。
"""
from __future__ import annotations

import copy
import hashlib
import re
from typing import Optional

from siu_studio.manifest import validate_manifest

# --------------------------------------------------------------------------- #
# 内部构造助手（仅用于拼出规范 dict，不承担校验职责）
# --------------------------------------------------------------------------- #

_TEXT_LIMIT = 200
_LONG_TEXT_LIMIT = 500


def _field(key: str, label: str, ftype: str, required: bool = False,
           *, options: Optional[list[str]] = None, max_len: Optional[int] = None,
           default=None) -> dict:
    f: dict = {
        "key": key,
        "label": label,
        "type": ftype,
        "required": required,
        "default": "" if default is None else default,
    }
    if ftype == "enum":
        f["options"] = list(options or [])
    if ftype in ("text", "long_text"):
        f["max_len"] = max_len or (_LONG_TEXT_LIMIT if ftype == "long_text" else _TEXT_LIMIT)
    return f


def _layout(entity: str, label: str, keys: list[str],
            submit_label: str, empty_text: str) -> dict:
    return {
        "components": [
            {"type": "section", "title": "录入"},
            {"type": "form", "entity": entity, "fields": list(keys),
             "submit_label": submit_label},
            {"type": "section", "title": f"{label}列表"},
            {"type": "list", "entity": entity, "fields": list(keys),
             "empty_text": empty_text},
        ]
    }


def _workflows(entity: str) -> list[dict]:
    return [{"trigger": "manual", "name": "create", "action": "create_record",
             "entity": entity}]


def _permissions() -> dict:
    return {
        "read": {"own_data": True, "memory": False, "profile": False,
                 "local_files": False},
        "write": {"own_data": True},
        "tools": [],
        "network": "none",
    }


def _manifest(*, mid: str, name: str, description: str, kind: str, board: str,
              entity: str, label: str, fields: list[dict],
              submit_label: str, empty_text: str) -> dict:
    keys = [f["key"] for f in fields]
    return {
        "schema_version": 1,
        "id": mid,
        "name": name,
        "version": "0.1.0",
        "description": description,
        "kind": kind,
        "board": board,
        "author": "user",
        "min_siu_version": "2.3.0",
        "schema": {"entity": entity, "label": label, "fields": fields},
        "layout": _layout(entity, label, keys, submit_label, empty_text),
        "workflows": _workflows(entity),
        "permissions": _permissions(),
    }


# --------------------------------------------------------------------------- #
# 内置模板（原始 dict，未经 validate_manifest 处理，但按规范填写）
# --------------------------------------------------------------------------- #

TEMPLATES: list[dict] = [
    _manifest(
        mid="paper-manager",
        name="科研论文管理",
        description="管理论文投稿进度",
        kind="list",
        board="work",
        entity="paper",
        label="论文",
        fields=[
            _field("title", "标题", "text", required=True, max_len=200),
            _field("venue", "期刊/会议", "text", required=False, max_len=80),
            _field("status", "状态", "enum", required=False,
                   options=["撰写中", "已投稿", "已接收"], default="撰写中"),
            _field("submitted_on", "投稿日期", "date", required=False, default=""),
        ],
        submit_label="添加论文",
        empty_text="还没有论文",
    ),
    _manifest(
        mid="reading-list",
        name="阅读清单",
        description="记录想读和在读的书",
        kind="list",
        board="life",
        entity="book",
        label="书",
        fields=[
            _field("title", "书名", "text", required=True, max_len=120),
            _field("author", "作者", "text", required=False, max_len=60),
            _field("status", "阅读状态", "enum", required=False,
                   options=["未开始", "阅读中", "已读完"], default="未开始"),
            _field("started_on", "开始日期", "date", required=False, default=""),
        ],
        submit_label="添加书籍",
        empty_text="还没有记录",
    ),
    _manifest(
        mid="fitness-checkin",
        name="健身打卡",
        description="记录每次健身锻炼打卡",
        kind="list",
        board="life",
        entity="workout",
        label="锻炼打卡",
        fields=[
            _field("date", "日期", "date", required=True, default=""),
            _field("exercise", "锻炼项目", "text", required=True, max_len=80),
            _field("duration", "时长(分钟)", "number", required=False, default=0),
            _field("done", "是否完成", "bool", required=False, default=True),
        ],
        submit_label="记一次打卡",
        empty_text="还没有打卡记录",
    ),
    _manifest(
        mid="expense-ledger",
        name="记账",
        description="记录日常收支与账单",
        kind="list",
        board="life",
        entity="expense",
        label="账单",
        fields=[
            _field("amount", "金额", "number", required=True, default=0),
            _field("category", "分类", "enum", required=False,
                   options=["餐饮", "交通", "购物", "住宿", "其他"], default="其他"),
            _field("note", "备注", "text", required=False, max_len=200),
            _field("spent_on", "花费日期", "date", required=True, default=""),
        ],
        submit_label="记一笔",
        empty_text="还没有账单",
    ),
    _manifest(
        mid="interview-tracker",
        name="面试追踪",
        description="跟踪求职与面试进度",
        kind="list",
        board="work",
        entity="interview",
        label="面试",
        fields=[
            _field("company", "公司", "text", required=True, max_len=80),
            _field("position", "岗位", "text", required=True, max_len=80),
            _field("status", "状态", "enum", required=False,
                   options=["投递中", "笔试中", "面试中", "已offer", "已拒绝"],
                   default="投递中"),
            _field("scheduled_at", "面试时间", "time", required=False, default=""),
            _field("notes", "备注", "long_text", required=False, max_len=500),
        ],
        submit_label="记录面试",
        empty_text="还没有面试记录",
    ),
]

# 模板关键词（小写匹配）；与模板 id 一一对应，不写进 manifest dict 以免污染校验对象。
_KEYWORDS: dict[str, list[str]] = {
    "paper-manager": ["论文", "投稿", "期刊", "sci", "paper", "顶会", "会议"],
    "reading-list": ["阅读", "读书", "书单", "book", "看完"],
    "fitness-checkin": ["打卡", "健身", "锻炼", "workout", "运动"],
    "expense-ledger": ["记账", "账单", "花费", "开支", "消费", "账本", "expense"],
    "interview-tracker": ["面试", "求职", "offer", "interview", "投递", "笔试"],
}

def _slug_id(description: str) -> str:
    digest = hashlib.md5((description or "").encode("utf-8")).hexdigest()[:8]
    return f"generic-{digest}"


def _clean_name(description: str) -> str:
    name = (description or "").strip()
    name = re.sub(r"\s+", " ", name)
    if not name:
        return "通用清单"
    return name[:20]


def _split_tokens(description: str) -> list[str]:
    parts = re.split(r"[，、,；;／/\n\r\t ]+", description or "")
    tokens: list[str] = []
    seen: set[str] = set()
    for raw in parts:
        tok = re.sub(r"^[^\w一-龥]+|[^\w一-龥]+$", "", raw.strip())
        if not tok or tok in seen:
            continue
        seen.add(tok)
        tokens.append(tok)
    return tokens


# --------------------------------------------------------------------------- #
# 对外 API（CONTRACT §2.6）
# --------------------------------------------------------------------------- #

def template_by_id(tid: str) -> Optional[dict]:
    """按模板 id 返回原始模板的深拷贝；不存在返回 None。"""
    for tpl in TEMPLATES:
        if tpl["id"] == tid:
            return copy.deepcopy(tpl)
    return None


def match_template(text: str) -> Optional[dict]:
    """关键词打分命中，返回**已过校验**的规范化 manifest；未命中返回 None。"""
    if not isinstance(text, str) or not text.strip():
        return None
    hay = text.lower()
    best: Optional[dict] = None
    best_score = 0
    for tpl in TEMPLATES:
        score = sum(1 for kw in _KEYWORDS[tpl["id"]] if kw.lower() in hay)
        if score > best_score:
            best, best_score = tpl, score
    if best is None or best_score == 0:
        return None
    return validate_manifest(copy.deepcopy(best))


def generic_manifest(description: str, *, kind_hint: Optional[str] = None) -> dict:
    """模板未命中时，从描述里切字段生成一个通用清单 manifest（必须过校验）。"""
    tokens = _split_tokens(description)[:8]
    if len(tokens) < 2:
        tokens = (tokens + ["标题", "备注"])[:2]
    if len(tokens) < 2:
        tokens = ["标题", "备注"]

    allowed_kinds = {"list", "form", "cards", "timeline", "note"}
    kind = kind_hint if kind_hint in allowed_kinds else "list"

    fields: list[dict] = []
    keys: list[str] = []
    for idx, label in enumerate(tokens, start=1):
        key = f"field_{idx}"
        fields.append(_field(key, label[:20], "text", required=(idx == 1),
                             max_len=_TEXT_LIMIT))
        keys.append(key)

    raw = {
        "schema_version": 1,
        "id": _slug_id(description),
        "name": _clean_name(description),
        "version": "0.1.0",
        "description": (description or "").strip()[:200],
        "kind": kind,
        "board": "work",
        "author": "user",
        "min_siu_version": "2.3.0",
        "schema": {"entity": "item", "label": "条目", "fields": fields},
        "layout": _layout("item", "条目", keys, "添加记录", "还没有记录"),
        "workflows": _workflows("item"),
        "permissions": _permissions(),
    }
    return validate_manifest(raw)
