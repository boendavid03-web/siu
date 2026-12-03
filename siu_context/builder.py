# -*- coding: utf-8 -*-
"""上下文核心：挑选 / 排序 / 截断 / 隐私过滤 / 来源记账。

只做"读 + 算"，不写库、不发请求。调用方（proxy）负责把结果拼进 system，
并把 `context_used` 通过 SSE 发给前端。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

_CJK = re.compile(r"[\u4e00-\u9fff]")


def estimate_tokens(text: str) -> int:
    """与 siu_memory.engine 相同的启发式：CJK 1:1，其余 4 字符 1 token 向上取整。"""
    s = str(text or "")
    cjk = len(_CJK.findall(s))
    return cjk + (len(s) - cjk + 3) // 4


@dataclass
class ContextBudget:
    total: int = 3000
    memory: int = 900
    profile: int = 300
    schedule: int = 400
    interest: int = 200
    timeline: int = 200
    max_memories: int = 6


@dataclass
class Block:
    kind: str          # memory / profile / schedule / interest / timeline
    id: str
    source: str
    text: str
    tokens: int
    why: str
    priority: int      # 越小越先保留
    meta: Dict[str, Any] = field(default_factory=dict)  # 结构化补充（如记忆类型/正文摘要）

    def as_dict(self) -> Dict[str, Any]:
        out = {
            "kind": self.kind,
            "id": self.id,
            "source": self.source,
            "why": self.why,
            "tokens": self.tokens,
        }
        if self.meta:
            out["meta"] = dict(self.meta)
        return out


@dataclass
class ContextResult:
    system_extra: str
    context_used: Dict[str, Any]
    blocks: List[Block] = field(default_factory=list)
    blocked: List[Dict[str, str]] = field(default_factory=list)

    def __iter__(self):  # 允许 `system, used = result`
        yield self.system_extra
        yield self.context_used


_SECTION = {
    "memory": "【本地长期记忆·按需检索】",
    "profile": "【AI 眼中的你·画像摘要】",
    "schedule": "【课表】",
    "interest": "【兴趣档案】",
    "timeline": "【最近变化】",
}

_PROFILE_PRIORITY = (
    "goal_long", "role", "project", "interaction_pref",
    "goal_short", "interest_long", "habit", "skill",
)

_LEAD = {
    "memory": "以下是从用户本机记忆库检索到的、与当前话题最相关的记录（按相关度+重要度排序）。"
              "只在与问题相关时参考，不要逐字复述，不要编造记忆里没有的内容；"
              "与用户当前说法冲突时以用户当前说法为准：",
    "profile": "以下是系统对用户的画像条目（带来源与确认状态）。未确认的只是推断，"
               "不要当成事实陈述，也不要逐条复述：",
    "schedule": "用户课表（已记忆，供课前提醒/课件归类/作业关联参考）：",
    "interest": "已建立的兴趣档案（细化项已确认，不要重复建档）：",
    "timeline": "用户最近几天的认知变化（新增/确认/纠正/删除的条目），仅供理解脉络，不要逐条复述：",
}


def _last_user_text(messages: Any) -> str:
    if not isinstance(messages, list):
        return ""
    for m in reversed(messages):
        if isinstance(m, dict) and m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, str):
                return c
            if isinstance(c, list):  # 多模态：拼接 text 片段
                return " ".join(str(p.get("text") or "") for p in c if isinstance(p, dict))
    return ""


def _clip(text: str, limit: int) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[:limit] + "…"


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def _dupe_of_memory(value: str, memory_texts: List[str]) -> bool:
    v = _norm(value)
    if len(v) < 12:
        return False
    for t in memory_texts:
        n = _norm(t)
        if not n:
            continue
        if v in n or n in v:
            return True
        # 前 12 字相同也视为重复（防止长句只差标点）
        if len(v) >= 12 and len(n) >= 12 and v[:12] == n[:12]:
            return True
    return False


def _trim_to_budget(candidates: List[Block], per_kind_budget: Dict[str, int]) -> List[Block]:
    """按 priority 升序保留，同类累计不超过该类预算。"""
    used: Dict[str, int] = {}
    kept: List[Block] = []
    for b in sorted(candidates, key=lambda x: (x.priority, x.tokens)):
        cap = per_kind_budget.get(b.kind)
        if cap is not None and used.get(b.kind, 0) + b.tokens > cap:
            # 该类还没有任何块、且预算放得下一条精简版时，宁可截短也保留 1 条，
            # 避免"预算调小 → 一条记忆都进不去"。
            remaining = cap - used.get(b.kind, 0)
            if used.get(b.kind, 0) == 0 and remaining >= 40:
                text = b.text
                while text and estimate_tokens(text + "…") > remaining:
                    text = text[:-10]
                if text:
                    b.text = text + "…"
                    b.tokens = estimate_tokens(b.text)
                    used[b.kind] = b.tokens
                    kept.append(b)
                continue
            continue
        used[b.kind] = used.get(b.kind, 0) + b.tokens
        kept.append(b)
    order = {"memory": 0, "profile": 1, "schedule": 2, "interest": 3, "timeline": 4}
    kept.sort(key=lambda x: (order.get(x.kind, 9), x.priority))
    return kept


def build_context(
    payload: Dict[str, Any],
    *,
    store: Any = None,
    profile: Any = None,
    local_model: bool = False,
    budget: Optional[ContextBudget] = None,
    privacy: Any = None,
    query: Optional[str] = None,
) -> ContextResult:
    """构建上下文块。

    Args:
        payload: `/chat` 的请求体（读 messages / use_memory / memory_budget /
                 memory_query / schedule / interests）。
        store: 记忆库（需有 `search(q, limit, token_budget)`）。
        profile: 画像库（需有 `snapshot()`，可选 `timeline(days)`）。
        local_model: 目标模型是否在本机；False 时敏感记忆不出站。
        privacy: 需提供 `allows(item, *, local) -> bool`；None 视为全部允许。
        query: 覆盖检索词（默认取最后一条用户消息，其次 memory_query）。
    """
    budget = budget or ContextBudget()
    try:
        req_budget = int(payload.get("memory_budget") or budget.memory)
    except (TypeError, ValueError):
        req_budget = budget.memory
    budget.memory = max(200, min(budget.memory, req_budget))

    q = str(query or payload.get("memory_query") or _last_user_text(payload.get("messages")) or "")[:500]
    blocks: List[Block] = []
    blocked: List[Dict[str, str]] = []
    dropped: List[Dict[str, str]] = []

    # ---------- 记忆 ----------
    memory_texts: List[str] = []
    if store is not None and payload.get("use_memory", True) and q.strip():
        try:
            found = store.search(q, limit=budget.max_memories,
                                 token_budget=budget.memory) or {}
        except Exception:  # noqa: BLE001 检索失败不影响对话
            found = {}
        for idx, it in enumerate(found.get("items") or []):
            if not isinstance(it, dict) or not it.get("content"):
                continue
            mid = str(it.get("memory_id") or "")
            if privacy is not None:
                try:
                    ok = bool(privacy.allows(it, local=local_model))
                except TypeError:  # 兼容只接受位置参的实现
                    ok = bool(privacy.allows(it, local_model))
                if not ok:
                    blocked.append({"kind": "memory", "id": mid,
                                    "reason": "remote_sensitive_memory"})
                    continue
            text = _clip(it.get("content"), 400)
            memory_texts.append(text)
            rel = it.get("_rel")
            why = "类型 %s" % (it.get("memory_type") or "-")
            if isinstance(rel, (int, float)):
                why = "覆盖率 %.2f；" % float(rel) + why
            why += "；重要度 %.1f" % float(it.get("importance") or 0.5)
            blocks.append(Block("memory", mid, "sqlite",
                                "- [%s] %s" % (it.get("memory_type") or "", text),
                                estimate_tokens(text), why, 10 + idx,
                                meta={"memory_type": it.get("memory_type") or "",
                                      "content": text[:200],
                                      "importance": float(it.get("importance") or 0.5)}))

    # ---------- 画像 ----------
    profile_items: List[Dict[str, Any]] = []
    if profile is not None:
        try:
            snap = profile.snapshot() or {}
        except Exception:  # noqa: BLE001
            snap = {}
        dims = snap.get("dimensions") or {}
        for dim in _PROFILE_PRIORITY:
            for e in (dims.get(dim) or [])[:6]:
                if not isinstance(e, dict) or not e.get("value"):
                    continue
                val = str(e.get("value"))
                if _dupe_of_memory(val, memory_texts):
                    continue
                confirmed = bool(e.get("confirmed"))
                line = "- [%s] %s%s" % (dim, _clip(val, 160), "" if confirmed else "（推断，未确认）")
                profile_items.append({
                    "dim": dim, "line": line, "confirmed": confirmed,
                    "entry_id": str(e.get("entry_id") or ""),
                    "conf": float(e.get("confidence") or 0.5),
                })
        profile_items.sort(key=lambda x: (not x["confirmed"], -x["conf"]))
        for i, p in enumerate(profile_items):
            blocks.append(Block("profile", p["entry_id"] or p["dim"], "profile", p["line"],
                                estimate_tokens(p["line"]),
                                "维度 %s；%s" % (p["dim"], "已确认" if p["confirmed"] else "推断"),
                                100 + _PROFILE_PRIORITY.index(p["dim"]) * 5 + i,
                                meta={"dim": p["dim"], "confirmed": p["confirmed"]}))

    # ---------- 课表 ----------
    schedule = payload.get("schedule")
    if isinstance(schedule, list):
        for i, s in enumerate([x for x in schedule if isinstance(x, dict) and x.get("course")][:40]):
            line = "- %s %s %s%s" % (s.get("day", ""), s.get("time", ""), s.get("course", ""),
                                     ("（" + str(s.get("room")) + "）" if s.get("room") else ""))
            blocks.append(Block("schedule", "sc-%d" % i, "state", line,
                                estimate_tokens(line), "课表条目", 200 + i))

    # ---------- 兴趣 ----------
    interests = payload.get("interests")
    if isinstance(interests, list):
        for i, it in enumerate([x for x in interests if isinstance(x, dict) and x.get("topic")][:30]):
            details = it.get("details") or []
            line = "- " + str(it.get("topic")) + ("：" + "、".join(str(d) for d in details) if details else "")
            blocks.append(Block("interest", "it-%d" % i, "state", line,
                                estimate_tokens(line), "已建兴趣档案", 300 + i))

    # ---------- 最近变化 ----------
    if profile is not None:
        try:
            tl = profile.timeline(days=7) or {}
        except Exception:  # noqa: BLE001
            tl = {}
        for i, e in enumerate((tl.get("items") or [])[:20]):
            if not isinstance(e, dict):
                continue
            when = str(e.get("changed_at") or e.get("created_at") or "")[:10]
            act = str(e.get("action") or "")
            val = _clip(e.get("value") or (e.get("snapshot") or {}).get("value") or "", 60)
            if not val:
                continue
            line = "- %s %s %s" % (when, act, val)
            blocks.append(Block("timeline", str(e.get("hist_id") or e.get("entry_id") or i), "profile",
                                line, estimate_tokens(line), "近 7 天画像变更", 400 + i,
                                meta={"when": when, "action": act}))

    # ---------- 预算：总量 + 分类 ----------
    per_kind = {"memory": budget.memory, "profile": budget.profile,
                "schedule": budget.schedule, "interest": budget.interest,
                "timeline": budget.timeline}
    kept = _trim_to_budget(blocks, per_kind)
    kept_ids = {id(b) for b in kept}
    for b in blocks:
        if id(b) not in kept_ids:
            dropped.append({"kind": b.kind, "id": b.id, "reason": "budget"})

    total = sum(b.tokens for b in kept)
    if total > budget.total:  # 极端情况（各分类都在预算内但总量超）：从低优先级砍
        order = {"timeline": 0, "interest": 1, "schedule": 2, "profile": 3, "memory": 4}
        kept.sort(key=lambda b: (order.get(b.kind, 9), -b.tokens))
        while kept and total > budget.total:
            b = kept.pop(0)
            total -= b.tokens
            dropped.append({"kind": b.kind, "id": b.id, "reason": "budget"})
        order2 = {"memory": 0, "profile": 1, "schedule": 2, "interest": 3, "timeline": 4}
        kept.sort(key=lambda b: (order2.get(b.kind, 9), b.priority))

    # ---------- 拼装 ----------
    parts: List[str] = []
    tokens_by_kind: Dict[str, int] = {}
    for kind in ("memory", "profile", "schedule", "interest", "timeline"):
        group = [b for b in kept if b.kind == kind]
        if not group:
            continue
        tokens_by_kind[kind] = sum(b.tokens for b in group)
        parts.append("\n\n" + _SECTION[kind] + "\n" + _LEAD[kind] + "\n"
                     + "\n".join(b.text for b in group))
    system_extra = "".join(parts)

    context_used: Dict[str, Any] = {
        "local_model": bool(local_model),
        "budget": int(budget.total),
        "tokens": {
            "system": 0,  # 由调用方补上静态 system 的估算
            "memories": tokens_by_kind.get("memory", 0),
            "profile": tokens_by_kind.get("profile", 0),
            "schedule": tokens_by_kind.get("schedule", 0),
            "timeline": tokens_by_kind.get("timeline", 0),
            "interest": tokens_by_kind.get("interest", 0),
            "total": sum(tokens_by_kind.values()),
        },
        "blocks": [b.as_dict() for b in kept],
        "blocked": blocked,
        "dropped": dropped,
    }
    return ContextResult(system_extra, context_used, kept, blocked)
