# -*- coding: utf-8 -*-
"""模型输出标记的结构化解析与严格校验（Phase 0 安全修复）。

问题背景：旧实现里前端用正则把 [[SIU_XXX {...}]] 直接从模型输出里抠出来就改用户状态，
没有类型、长度、范围校验，模型被诱导（比如附件注入）输出一条畸形标记就能污染状态。

本模块把“解析”和“校验”做成一个受控入口：
- 只认识白名单里的标记类型；
- 每条标记必须是 JSON 对象、字段类型/长度/枚举合法、单条体积受限；
- 未知字段直接丢弃，禁止 user_id / owner / role 之类越权字段；
- 返回 clean 文本（去掉标记后的正文）与逐条结果，非法标记进 rejected，绝不静默应用。

纯标准库，可被后端 import，也可被测试单独 import。
"""
from __future__ import annotations

import json
import re

__all__ = ["parse_markers", "strip_markers", "MARKER_KINDS", "MARKER_SPEC_VERSION"]

MARKER_SPEC_VERSION = "1.0"

MARKER_RE = re.compile(r"\[\[(SIU_[A-Z_]+)\s*(\{[\s\S]*?\})\s*\]\]")

MAX_MARKER_BYTES = 2000
MAX_MARKERS_PER_KIND = 5
_FORBIDDEN_KEYS = {"user_id", "uid", "owner", "account", "role", "system", "is_admin"}

_DAYS = {"周一", "周二", "周三", "周四", "周五", "周六", "周日"}
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SECTION = {"方向", "方式", "偏好", "状态"}
_MODES = {"general", "study", "fun"}


def _s(v, lo: int, hi: int):
    """字符串字段：必须是 str，去首尾空白后长度在 [lo, hi]，返回 (ok, value)。"""
    if not isinstance(v, str):
        return False, ""
    t = v.strip()
    return (lo <= len(t) <= hi), t


def _n(v, lo: float, hi: float):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False, 0.0
    f = float(v)
    return (lo <= f <= hi), f


def _b(v):
    return isinstance(v, bool), bool(v)


def _list_str(v, max_items: int, max_len: int):
    if not isinstance(v, list) or len(v) > max_items:
        return False, []
    out = []
    for x in v:
        if not isinstance(x, str):
            return False, []
        t = x.strip()[:max_len]
        if t:
            out.append(t)
    return True, out


def _spec_task(p):
    out = {}
    ok, out["title"] = _s(p.get("title"), 1, 80)
    if not ok:
        return None, "title 必须是 1–80 字字符串"
    for k, hi in (("due", 40), ("estimate", 20), ("category", 20), ("note", 200)):
        if k in p:
            ok, val = _s(p.get(k, ""), 0, hi)
            if not ok:
                return None, "%s 必须是 <=%d 字字符串" % (k, hi)
            out[k] = val
    if "weight" in p:
        ok, w = _n(p.get("weight"), 1, 5)
        if not ok:
            return None, "weight 必须是 1–5 的数字"
        out["weight"] = int(w)
    if "done" in p:
        ok, out["done"] = _b(p.get("done"))
        if not ok:
            return None, "done 必须是布尔值"
    return out, ""


def _spec_habit(p):
    out = {}
    ok, out["action"] = _s(p.get("action"), 1, 10)
    if not ok or out["action"] not in {"add", "update", "remove", "check"}:
        return None, "action 只能是 add/update/remove/check"
    ok, out["title"] = _s(p.get("title"), 1, 40)
    if not ok:
        return None, "title 必须是 1–40 字字符串"
    ok, out["detail"] = _s(p.get("detail", ""), 0, 200)
    if not ok:
        return None, "detail 必须 <=200 字字符串"
    return out, ""


def _spec_memory(p):
    out = {}
    ok, out["text"] = _s(p.get("text"), 1, 500)
    if not ok:
        return None, "text 必须是 1–500 字字符串"
    ok, sec = _s(p.get("section", "偏好"), 1, 4)
    if not ok or sec not in _SECTION:
        return None, "section 只能是 方向/方式/偏好/状态"
    out["section"] = sec
    return out, ""


def _spec_interest(p):
    out = {}
    ok, out["topic"] = _s(p.get("topic") or p.get("text"), 1, 40)
    if not ok:
        return None, "topic 必须是 1–40 字字符串"
    ok, details = _list_str(p.get("details", []), 10, 40)
    if not ok:
        return None, "details 必须是最多 10 条的字符串数组"
    out["details"] = details
    return out, ""


def _spec_expense(p):
    out = {}
    ok, amt = _n(p.get("amount"), 0.01, 10_000_000)
    if not ok:
        return None, "amount 必须是 0.01–1e7 的数字"
    out["amount"] = amt
    ok, out["category"] = _s(p.get("category", "其他"), 1, 12)
    if not ok:
        return None, "category 必须 <=12 字"
    ok, out["note"] = _s(p.get("note", ""), 0, 60)
    if not ok:
        return None, "note 必须 <=60 字"
    date = p.get("date", "")
    if date:
        if not isinstance(date, str) or not _DATE.match(date.strip()):
            return None, "date 必须是 YYYY-MM-DD"
        out["date"] = date.strip()
    else:
        out["date"] = ""
    if "income" in p:
        ok, out["income"] = _b(p.get("income"))
        if not ok:
            return None, "income 必须是布尔值"
    return out, ""


def _spec_sub(p):
    out = {}
    ok, out["name"] = _s(p.get("name"), 1, 40)
    if not ok:
        return None, "name 必须是 1–40 字字符串"
    ok, amt = _n(p.get("amount"), 0, 10_000_000)
    if not ok:
        return None, "amount 必须是非负数字"
    out["amount"] = amt
    ok, cyc = _s(p.get("cycle", ""), 0, 4)
    if not ok or cyc not in {"", "日", "周", "月", "年"}:
        return None, "cycle 只能是 日/周/月/年"
    out["cycle"] = cyc
    return out, ""


def _spec_push(p):
    out = {}
    ok, out["enabled"] = _b(p.get("enabled"))
    if not ok:
        return None, "enabled 必须是布尔值"
    ok, freq = _s(p.get("freq", "daily"), 1, 10)
    if not ok or freq not in {"daily", "weekly"}:
        return None, "freq 只能是 daily/weekly"
    out["freq"] = freq
    ok, t = _s(p.get("time", ""), 1, 5)
    if not ok or not _HHMM.match(t):
        return None, "time 必须是 HH:MM"
    out["time"] = t
    return out, ""


def _spec_mode(p):
    ok, m = _s(p.get("mode"), 1, 10)
    if not ok or m not in _MODES:
        return None, "mode 只能是 general/study/fun"
    return {"mode": m}, ""


def _spec_schedule(p):
    out = {}
    ok, out["course"] = _s(p.get("course"), 1, 40)
    if not ok:
        return None, "course 必须是 1–40 字字符串"
    ok, day = _s(p.get("day"), 1, 3)
    if not ok or day not in _DAYS:
        return None, "day 必须是 周一…周日"
    out["day"] = day
    ok, t = _s(p.get("time", ""), 1, 20)
    if not ok:
        return None, "time 必须 <=20 字"
    out["time"] = t
    for k, hi in (("room", 40), ("teacher", 20), ("weeks", 20)):
        ok, val = _s(p.get(k, ""), 0, hi)
        if not ok:
            return None, "%s 必须 <=%d 字" % (k, hi)
        out[k] = val
    return out, ""


def _spec_candidate(p):
    ok, kind = _s(p.get("kind"), 1, 12)
    if not ok or kind not in {"task", "memory", "interest"}:
        return None, "kind 只能是 task/memory/interest"
    payload = p.get("payload")
    if not isinstance(payload, dict) or len(json.dumps(payload, ensure_ascii=False)) > 1200:
        return None, "payload 必须是 <=1200 字符的 JSON 对象"
    return {"kind": kind, "payload": payload}, ""


def _spec_opp(p):
    out = {}
    ok, out["title"] = _s(p.get("title") or p.get("text"), 1, 80)
    if not ok:
        return None, "title 必须是 1–80 字字符串"
    for k, hi in (("org", 60), ("deadline", 40), ("note", 200), ("link", 200)):
        if k in p:
            ok, val = _s(p.get(k, ""), 0, hi)
            if not ok:
                return None, "%s 必须 <=%d 字" % (k, hi)
            out[k] = val
    return out, ""


_SPECS = {
    "SIU_TASK": _spec_task,
    "SIU_HABIT": _spec_habit,
    "SIU_MEMORY": _spec_memory,
    "SIU_INTEREST": _spec_interest,
    "SIU_EXPENSE": _spec_expense,
    "SIU_SUB": _spec_sub,
    "SIU_PUSH": _spec_push,
    "SIU_MODE": _spec_mode,
    "SIU_SCHEDULE": _spec_schedule,
    "SIU_CANDIDATE": _spec_candidate,
    "SIU_OPP": _spec_opp,
}
MARKER_KINDS = tuple(sorted(_SPECS))


def parse_markers(text: str, *, max_total: int = 20) -> dict:
    """解析文本里的 SIU 标记并严格校验。

    返回 {"clean": 去标记正文, "markers": [合法条目...], "rejected": [拒绝条目...], "spec_version": ...}
    合法条目：{"kind": "SIU_TASK", "payload": {...}}；拒绝条目：{"kind","raw","error"}。
    """
    raw = str(text or "")
    accepted, rejected = [], []
    per_kind = {}
    pieces = []
    last = 0
    for m in MARKER_RE.finditer(raw):
        pieces.append(raw[last:m.start()])
        last = m.end()
        kind, blob = m.group(1), m.group(2)
        if kind not in _SPECS:
            rejected.append({"kind": kind, "raw": blob[:200], "error": "未知标记类型"})
            continue
        if len(blob.encode("utf-8")) > MAX_MARKER_BYTES:
            rejected.append({"kind": kind, "raw": blob[:200], "error": "标记体积超限"})
            continue
        if per_kind.get(kind, 0) >= MAX_MARKERS_PER_KIND:
            rejected.append({"kind": kind, "raw": blob[:200], "error": "同类标记超过 %d 条" % MAX_MARKERS_PER_KIND})
            continue
        try:
            payload = json.loads(blob)
        except json.JSONDecodeError as e:
            rejected.append({"kind": kind, "raw": blob[:200], "error": "JSON 解析失败：%s" % e})
            continue
        if not isinstance(payload, dict):
            rejected.append({"kind": kind, "raw": blob[:200], "error": "payload 必须是对象"})
            continue
        if _FORBIDDEN_KEYS & set(payload.keys()):
            rejected.append({"kind": kind, "raw": blob[:200], "error": "包含越权字段"})
            continue
        valid, err = _SPECS[kind](payload)
        if not valid:
            rejected.append({"kind": kind, "raw": blob[:200], "error": err})
            continue
        if len(accepted) >= max_total:
            rejected.append({"kind": kind, "raw": blob[:200], "error": "单轮标记总数超过 %d 条" % max_total})
            continue
        per_kind[kind] = per_kind.get(kind, 0) + 1
        accepted.append({"kind": kind, "payload": valid})
    pieces.append(raw[last:])
    clean = "".join(pieces)
    # 多人格结构标记（无 JSON 载荷）先保护起来，避免被下面的“畸形标记”清洗误删。
    dual_tokens = []
    def _stash_dual(mm):
        dual_tokens.append(mm.group(0))
        return "\x00SIUDUAL%d\x00" % (len(dual_tokens) - 1)
    clean = re.sub(r"\[\[SIU_DUAL[A-D]\]\]", _stash_dual, clean)
    # 畸形/被截断的标记：主正则没匹配上（JSON 不完整），但仍在正文里 —— 一律视为拒绝并从正文移除，
    # 避免它们原样显示给用户、或被别处宽松的正则二次解析。
    broken = list(re.finditer(r"\[\[SIU_[A-Z_]+", clean))
    for m in broken:
        seg = clean[m.start():m.start() + 300]
        close = seg.find("]]")
        seg = seg[:close + 2] if close >= 0 else seg
        rejected.append({"kind": "SIU_UNPARSED", "raw": seg[:200], "error": "畸形标记（JSON 不完整）"})
    if broken:
        clean = re.sub(r"\[\[SIU_[A-Z_]+[\s\S]{0,300}?(\]\]|$)", "", clean)
    clean = re.sub(r"\[\[SIU_[A-Z_]*$", "", clean).strip()
    clean = re.sub(r"\x00SIUDUAL(\d+)\x00", lambda mm: dual_tokens[int(mm.group(1))], clean)
    return {"clean": clean, "markers": accepted, "rejected": rejected,
            "spec_version": MARKER_SPEC_VERSION}


def strip_markers(text: str) -> str:
    """只做“去标记”的纯文本清洗，用于历史数据修复（不改任何状态）。"""
    raw = str(text or "")
    cleaned = MARKER_RE.sub("", raw)
    return re.sub(r"\[\[SIU_[A-Z_]*$", "", cleaned).strip()


if __name__ == "__main__":  # 手工自检
    demo = '好，记下。[[SIU_MEMORY {"text":"喜欢具身智能","section":"方向"}]]'
    print(json.dumps(parse_markers(demo), ensure_ascii=False, indent=2))
