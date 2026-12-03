# -*- coding: utf-8 -*-
"""上下文核心：挑选 / 排序 / 截断 / 隐私过滤 / 来源记账。

只做"读 + 算"，不写库、不发请求。调用方（proxy）负责把结果拼进 system，
并把 `context_used` 通过 SSE 发给前端。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from .provenance import (
    R_DELETED,
    R_DISABLED,
    R_ERROR,
    R_MISSING,
    R_PRIVACY,
    R_TYPE,
    ProvenancePolicy,
    check_entry,
)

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
    "task": "【相关任务】",
}

_PROFILE_PRIORITY = (
    "goal_long", "role", "project", "interaction_pref",
    "goal_short", "interest_long", "habit", "skill",
)

MEMORY_TYPES = ("semantic", "episodic", "preference", "goal", "task",
                "reflection", "interaction")


def normalize_memory_types(payload: Dict[str, Any]):
    """解析 ``memory_types``：缺失 = 不限制；``[]`` = 一类都不发。

    非法值直接忽略；如果给了非空列表但没有任何合法项，结果为空集合
    （即"不要任何记忆"），绝不能被当成"未配置"而回退成全类型。
    """
    if not isinstance(payload, dict) or "memory_types" not in payload:
        return None
    raw = payload.get("memory_types")
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)):
        return set()
    return {t for t in raw if isinstance(t, str) and t in MEMORY_TYPES}


_LEAD = {
    "memory": "以下是从用户本机记忆库检索到的、与当前话题最相关的记录（按相关度+重要度排序）。"
              "只在与问题相关时参考，不要逐字复述，不要编造记忆里没有的内容；"
              "与用户当前说法冲突时以用户当前说法为准：",
    "task": "用户记忆库里的相关任务（供进度/待办参考）：",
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
    order = {"memory": 0, "task": 1, "profile": 2, "schedule": 3, "interest": 4,
             "timeline": 5}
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
    allowed_types: Optional[Iterable[str]] = None,
    participating_memory_ids: Optional[Iterable[str]] = None,
    memory_type_by_id: Optional[Mapping[str, str]] = None,
    provenance: Any = None,
) -> ContextResult:
    """构建上下文块。

    Args:
        payload: `/chat` 的请求体（读 messages / use_memory / memory_types /
                 memory_budget / memory_query / schedule / interests）。
        store: 记忆库（需有 `search(q, limit, token_budget)`）。
        profile: 画像库（需有 `snapshot()`，可选 `timeline(days)`）。
        local_model: 目标模型是否在本机；False 时按隐私策略过滤。
        privacy: 需提供 `allows(item, *, local) -> bool`；None 视为全部允许。
        query: 覆盖检索词（默认取最后一条用户消息，其次 memory_query）。
        allowed_types: 服务端授权范围（隐私设置），只能进一步收窄客户端请求。
        participating_memory_ids: 当前真正可用的记忆 id 集合；用于拦住
            "记忆被禁用/删除，但由它派生的画像仍被注入"的旁路。
        memory_type_by_id: memory_id -> memory_type；用于拦住
            "只允许 goal，但 preference 记忆通过画像/时间线派生块混进来"的旁路。
        provenance: 外部注入的来源策略（`ProvenancePolicy`）。为 None 且给了 store 时
            按 `effective_types` / `privacy` 自动构造。派生信息要求**全部**来源可用。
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

    # 客户端 memory_types ∩ 服务端授权；None 表示不限制。
    req_types = normalize_memory_types(payload)
    server_types = set(allowed_types) if allowed_types is not None else None
    effective_types = None
    if req_types is not None or server_types is not None:
        effective_types = set(MEMORY_TYPES) if req_types is None else set(req_types)
        if server_types is not None:
            effective_types &= server_types

    participating = None
    if participating_memory_ids is not None:
        participating = {str(x) for x in participating_memory_ids}
    # 统一来源策略：派生信息必须逐来源验证；store 缺失时策略为 None，
    # check_entry 会对"有来源却无法验证"的情况 fail-closed。
    prov = provenance
    if prov is None and store is not None:
        prov = ProvenancePolicy(store, allowed_types=effective_types,
                                privacy=privacy, local_model=local_model)
    elif prov is not None and effective_types is not None:
        # 外部策略可能只带服务端白名单；客户端的类型限制必须继续收窄，
        # 否则 memory_types=['goal'] 时 preference 来源仍会被策略放行。
        try:
            own = getattr(prov, "allowed_types", None)
            prov.allowed_types = (set(effective_types) if own is None
                                  else set(own) & set(effective_types))
        except Exception:  # noqa: BLE001 只读策略实现：不改它，交给 check_entry
            pass

    # ---------- 记忆 ----------
    memory_texts: List[str] = []
    use_memory = payload.get("use_memory", True)
    if isinstance(use_memory, str):
        use_memory = use_memory.strip().lower() not in ("0", "false", "no", "")
    if store is not None and use_memory and q.strip() and (effective_types is None or effective_types):
        try:
            found = store.search(q, limit=budget.max_memories,
                                 token_budget=budget.memory,
                                 types=sorted(effective_types) if effective_types is not None else None) or {}
        except TypeError:
            # 兼容不支持 types 参数的旧 store
            found = store.search(q, limit=budget.max_memories,
                                 token_budget=budget.memory) or {}
        except Exception:  # noqa: BLE001 检索失败不影响对话
            found = {}
        for idx, it in enumerate(found.get("items") or []):
            if not isinstance(it, dict) or not it.get("content"):
                continue
            mid = str(it.get("memory_id") or "")
            if participating is not None and mid not in participating:
                dropped.append({"kind": "memory", "id": mid, "reason": R_DISABLED})
                continue
            if prov is not None:
                v = prov.check_memory(it)
                if not v.allowed:
                    if v.reason == R_PRIVACY:
                        blocked.append({"kind": "memory", "id": mid,
                                        "reason": "remote_sensitive_memory"})
                    else:
                        dropped.append({"kind": "memory", "id": mid,
                                        "reason": v.reason or R_DISABLED})
                    continue
            else:
                if it.get("usage_enabled") is False or it.get("participates") is False:
                    dropped.append({"kind": "memory", "id": mid, "reason": "usage_disabled"})
                    continue
                if participating is not None and mid not in participating:
                    dropped.append({"kind": "memory", "id": mid, "reason": "usage_disabled"})
                    continue
                mtype0 = str(it.get("memory_type") or "")
                if effective_types is not None and mtype0 not in effective_types:
                    dropped.append({"kind": "memory", "id": mid, "reason": "memory_type"})
                    continue
                if privacy is not None:
                    try:
                        ok = bool(privacy.allows(it, local=local_model))
                    except TypeError:  # 兼容只接受位置参的实现
                        ok = bool(privacy.allows(it, local_model))
                    if not ok:
                        blocked.append({"kind": "memory", "id": mid,
                                        "reason": "remote_sensitive_memory"})
                        continue
            mtype = str(it.get("memory_type") or "")
            text = _clip(it.get("content"), 400)
            memory_texts.append(text)
            kind = "task" if mtype == "task" else "memory"
            rel = it.get("_rel")
            why = "按相关度与重要度检索命中"
            if isinstance(rel, (int, float)):
                why = "覆盖率 %.2f；重要度 %.1f" % (float(rel), float(it.get("importance") or 0.5))
            blocks.append(Block(kind, mid, "sqlite",
                                "- [%s] %s" % (mtype, text),
                                estimate_tokens(text), why, 10 + idx,
                                meta={"memory_type": mtype,
                                      "content": text[:200],
                                      "importance": float(it.get("importance") or 0.5)}))

    # ---------- 画像 ----------
    profile_items: List[Dict[str, Any]] = []
    dropped_profile_ids: set = set()
    drop_reasons: Dict[str, str] = {}
    if profile is not None and not use_memory:
        # 暂停个人上下文：画像/时间线都是长期记忆派生，必须一起关。
        dropped.append({"kind": "profile", "id": "*", "reason": "use_memory_off"})
    if profile is not None and use_memory:
        try:
            snap = profile.snapshot() or {}
        except Exception:  # noqa: BLE001
            snap = {}
        dims = snap.get("dimensions") or {}
        for dim in _PROFILE_PRIORITY:
            for e in (dims.get(dim) or [])[:6]:
                if not isinstance(e, dict) or not e.get("value"):
                    continue
                if str(e.get("status") or "active") != "active":
                    continue
                # 统一来源判定：多来源任一被禁用/删除/类型不允许/敏感不允许，
                # 整条画像都不发送（不删来源 ID 后继续发送融合内容）。
                mids = {str(x) for x in (e.get("memory_ids") or [])}
                if (mids and participating is not None
                        and not mids.issubset(participating)):
                    eid = str(e.get("entry_id") or "")
                    dropped_profile_ids.add(eid)
                    drop_reasons[eid] = R_DISABLED
                    dropped.append({"kind": "profile", "id": eid,
                                    "reason": R_DISABLED})
                    continue
                v = check_entry(e, prov)
                if not v.allowed:
                    eid = str(e.get("entry_id") or "")
                    dropped_profile_ids.add(eid)
                    drop_reasons[eid] = v.reason or R_MISSING
                    dropped.append({"kind": "profile", "id": eid,
                                    "reason": v.reason or R_MISSING})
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
                    "value": val,
                })
        profile_items.sort(key=lambda x: (not x["confirmed"], -x["conf"]))
        for i, p in enumerate(profile_items):
            blocks.append(Block("profile", p["entry_id"] or p["dim"], "profile", p["line"],
                                estimate_tokens(p["line"]),
                                "维度 %s；%s" % (p["dim"], "已确认" if p["confirmed"] else "推断"),
                                100 + _PROFILE_PRIORITY.index(p["dim"]) * 5 + i,
                                meta={"dim": p["dim"], "confirmed": p["confirmed"],
                                      "value": p["value"]}))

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
    if profile is not None and use_memory:
        try:
            tl = profile.timeline(days=7) or {}
        except Exception:  # noqa: BLE001
            tl = {}
        tl_items = tl.get("items") if isinstance(tl, dict) else tl
        for i, e in enumerate((tl_items or [])[:20]):
            if not isinstance(e, dict):
                continue
            eid = str(e.get("entry_id") or "")
            # 时间线独立判定：不依赖画像是否进上下文、是否被预算截断或排在前 6 条。
            snap = e.get("snapshot") if isinstance(e.get("snapshot"), dict) else {}
            extra = list(snap.get("memory_ids") or []) if isinstance(snap, dict) else []
            v = check_entry(e, prov, extra_ids=extra)
            if not v.allowed:
                dropped.append({"kind": "timeline", "id": eid,
                                "reason": v.reason or R_MISSING})
                continue
            if eid in dropped_profile_ids:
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
    per_kind = {"memory": budget.memory, "task": min(300, budget.memory),
                "profile": budget.profile,
                "schedule": budget.schedule, "interest": budget.interest,
                "timeline": budget.timeline}
    kept = _trim_to_budget(blocks, per_kind)
    kept_ids = {id(b) for b in kept}
    for b in blocks:
        if id(b) not in kept_ids:
            dropped.append({"kind": b.kind, "id": b.id, "reason": "budget"})

    total = sum(b.tokens for b in kept)
    if total > budget.total:  # 极端情况（各分类都在预算内但总量超）：从低优先级砍
        order = {"timeline": 0, "interest": 1, "schedule": 2, "profile": 3,
                 "task": 4, "memory": 5}
        kept.sort(key=lambda b: (order.get(b.kind, 9), -b.tokens))
        while kept and total > budget.total:
            b = kept.pop(0)
            total -= b.tokens
            dropped.append({"kind": b.kind, "id": b.id, "reason": "budget"})
        order2 = {"memory": 0, "task": 1, "profile": 2, "schedule": 3,
                  "interest": 4, "timeline": 5}
        kept.sort(key=lambda b: (order2.get(b.kind, 9), b.priority))

    # ---------- 拼装 ----------
    parts: List[str] = []
    tokens_by_kind: Dict[str, int] = {}
    for kind in ("memory", "task", "profile", "schedule", "interest", "timeline"):
        group = [b for b in kept if b.kind == kind]
        if not group:
            continue
        tokens_by_kind[kind] = sum(b.tokens for b in group)
        parts.append("\n\n" + _SECTION[kind] + "\n" + _LEAD[kind] + "\n"
                     + "\n".join(b.text for b in group))
    system_extra = "".join(parts)

    # ---------- 结构化来源（items 是权威；分组数组仅为旧前端兼容） ----------
    items: List[Dict[str, Any]] = []
    for b in kept:
        meta = b.meta or {}
        label = b.text
        if label.startswith("- "):
            label = label[2:]
        # 去掉 memory 的 "[type] " 前缀，只留正文
        if b.kind in ("memory", "task") and label.startswith("["):
            label = label.split("] ", 1)[-1]
        items.append({
            "id": b.id,
            "type": b.kind,
            "label": _clip(label, 200),
            "reason": b.why,
            "source": b.source,
            "confirmed": bool(meta.get("confirmed", True)),
        })

    def _group(kind: str):
        out = []
        for b in kept:
            if b.kind != kind:
                continue
            meta = b.meta or {}
            label = b.text[2:] if b.text.startswith("- ") else b.text
            if kind in ("memory", "task") and label.startswith("["):
                label = label.split("] ", 1)[-1]
            out.append({"id": b.id, "label": _clip(label, 200), "reason": b.why,
                        "memory_type": meta.get("memory_type") or "",
                        "dimension": meta.get("dim") or ""})
        return out

    dropped_counts = {"privacy": 0, "budget": 0, "disabled": 0, "type": 0}
    for d in blocked:
        dropped_counts["privacy"] += 1
    for d in dropped:
        reason = d.get("reason") or ""
        if reason == "budget":
            dropped_counts["budget"] += 1
        elif reason in ("usage_disabled", "memory_disabled"):
            dropped_counts["disabled"] += 1
        elif reason == "memory_type":
            dropped_counts["type"] += 1

    context_used: Dict[str, Any] = {
        "local_model": bool(local_model),
        "budget": int(budget.total),
        "tokens": {
            "system": 0,  # 由调用方补上静态 system 的估算
            "memories": tokens_by_kind.get("memory", 0) + tokens_by_kind.get("task", 0),
            "profile": tokens_by_kind.get("profile", 0),
            "schedule": tokens_by_kind.get("schedule", 0),
            "timeline": tokens_by_kind.get("timeline", 0),
            "interest": tokens_by_kind.get("interest", 0),
            "task": tokens_by_kind.get("task", 0),
            "total": sum(tokens_by_kind.values()),
        },
        "items": items,
        # 兼容 2.1 前端早期实现 / 旧 chip
        "memory": _group("memory"),
        "profile": _group("profile"),
        "task": _group("task"),
        "timeline": _group("timeline"),
        "blocks": [b.as_dict() for b in kept],
        "blocked": blocked,
        "dropped": dropped_counts,
        "dropped_items": dropped,
    }
    return ContextResult(system_extra, context_used, kept, blocked)
