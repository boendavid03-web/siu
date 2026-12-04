# -*- coding: utf-8 -*-
"""统一来源权限（Provenance Policy）。

目的：任何"派生信息"（画像、时间线、摘要、复盘、主动问题）在进入模型前，
都必须证明其**全部**来源仍然允许被使用。只要有一个来源被禁用、删除、替代、
类型不允许或敏感等级不允许，整条派生信息就不发送；不允许"删掉来源 ID 后
继续发送融合内容"。

设计原则：
- 默认最严格：多来源取交集，任一失败即整体失败。
- Fail-closed：来源无法解析（不存在、查询异常、记录不完整）时拒绝，而不是放行。
- 用户独立填写（source=user/manual，且没有 memory_ids）视为独立来源，不走记忆权限。
- 本模块只做判定，不拼文本、不改库。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set

# 明确表示"这条信息不依赖记忆"的来源标记。
INDEPENDENT_SOURCES = frozenset({"user", "manual", "explicit", "local"})
# 画像库自身的推断条目：记录在 profile_entries 里，不是记忆副本；
# 只要没有 memory_ids，就按画像原生数据处理（仍受否认/维度抑制约束）。
PROFILE_NATIVE_SOURCES = frozenset({"inferred"})

# 阻断原因（稳定字符串，前端/测试可直接断言）
R_DISABLED = "usage_disabled"
R_DELETED = "source_lifecycle"
R_TYPE = "memory_type"
R_PRIVACY = "privacy"
R_MISSING = "provenance_missing"
R_ERROR = "provenance_unavailable"


@dataclass
class Verdict:
    allowed: bool
    reason: str = ""
    blocked_ids: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {"allowed": self.allowed, "reason": self.reason,
                "blocked_ids": list(self.blocked_ids)}


def _ids(raw: Any) -> List[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        raw = [raw]
    out: List[str] = []
    seen: Set[str] = set()
    for x in raw:
        s = str(x or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


class ProvenancePolicy:
    """按当前会话的授权范围判定派生信息的来源是否全部可用。"""

    def __init__(self, store: Any = None, *, allowed_types: Optional[Iterable[str]] = None,
                 privacy: Any = None, local_model: bool = False):
        self.store = store
        self.allowed_types = set(allowed_types) if allowed_types is not None else None
        self.privacy = privacy
        self.local_model = bool(local_model)
        self._cache: Dict[str, Any] = {}

    # ------------------------------------------------------------------
    def _rows(self, ids: Iterable[str]) -> Dict[str, Any]:
        """按 ID 批量取记忆；异常向上抛，由调用方降级为 fail-closed。"""
        want = [i for i in _ids(ids) if i not in self._cache]
        if want and self.store is not None:
            fn = getattr(self.store, "get_many", None)
            if callable(fn):
                got = fn(want) or {}
            else:  # 兼容没有 get_many 的旧 store：逐条取
                got = {}
                for i in want:
                    row = self.store.get(i)
                    if row:
                        got[i] = row
            for i in want:
                self._cache[i] = got.get(i)
        return {i: self._cache.get(i) for i in ids if i in self._cache}

    # ------------------------------------------------------------------
    def check_memory(self, row: Any) -> Verdict:
        """单条原始记忆是否允许进入上下文（含派生来源递归检查）。"""
        return self._check_memory(row, seen=set(), depth=0)

    @staticmethod
    def _provenance_of(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        structured = row.get("structured_data")
        if isinstance(structured, str):
            try:
                structured = json.loads(structured or "{}")
            except (ValueError, TypeError):
                structured = {}
        if not isinstance(structured, dict):
            return None
        prov = structured.get("provenance")
        if isinstance(prov, str):
            try:
                prov = json.loads(prov or "{}")
            except (ValueError, TypeError):
                prov = {}
        return prov if isinstance(prov, dict) else None

    def _check_memory(self, row: Any, *, seen: Set[str], depth: int) -> Verdict:
        if not isinstance(row, dict):
            return Verdict(False, R_MISSING)
        mid = str(row.get("memory_id") or "")
        status = str(row.get("status") or "active")
        if status != "active":
            return Verdict(False, R_DELETED, [mid])
        enabled = row.get("usage_enabled", True)
        if enabled is False or row.get("participates") is False:
            return Verdict(False, R_DISABLED, [mid])
        if self.allowed_types is not None:
            mtype = str(row.get("memory_type") or "")
            if mtype not in self.allowed_types:
                return Verdict(False, R_TYPE, [mid])
        if self.privacy is not None:
            try:
                try:
                    ok = bool(self.privacy.allows(row, local=self.local_model))
                except TypeError:  # 位置参实现
                    ok = bool(self.privacy.allows(row, self.local_model))
            except Exception:  # noqa: BLE001 权限系统异常 → 不放行
                return Verdict(False, R_ERROR, [mid])
            if not ok:
                return Verdict(False, R_PRIVACY, [mid])

        # Derived rows must prove their whole lineage. A row that merely claims
        # to be independent cannot erase the parent sources it was built from.
        prov = self._provenance_of(row)
        if prov:
            parents = _ids(prov.get("parents"))[:32]
            if not parents:
                origin = str(prov.get("origin") or "").strip().lower()
                # A direct user statement has no memory parent and is its own
                # source. Model inference or an unnamed derived row must not
                # use that exemption.
                if origin in INDEPENDENT_SOURCES or origin == "user_answer":
                    return Verdict(True)
                return Verdict(False, R_MISSING, [mid])
            if depth >= 8:
                return Verdict(False, R_ERROR, [mid])
            if mid in seen:
                return Verdict(False, R_ERROR, [mid])
            next_seen = set(seen)
            next_seen.add(mid)
            for parent_id in parents:
                if parent_id in next_seen:
                    return Verdict(False, R_ERROR, [parent_id])
                try:
                    parent = self._rows([parent_id]).get(parent_id)
                except Exception:  # noqa: BLE001
                    return Verdict(False, R_ERROR, [parent_id])
                if parent is None:
                    return Verdict(False, R_MISSING, [parent_id])
                verdict = self._check_memory(parent, seen=next_seen, depth=depth + 1)
                if not verdict.allowed:
                    return Verdict(False, verdict.reason,
                                   verdict.blocked_ids or [parent_id])
        return Verdict(True)

    # ------------------------------------------------------------------
    def check(self, entry: Any, *, extra_ids: Optional[Iterable[str]] = None) -> Verdict:
        """派生条目（画像/时间线/摘要等）的整体判定。

        规则：
        - 有 memory_ids：每一条都必须能解析且通过 check_memory；任一失败 → 整体拒绝。
        - 没有 memory_ids：只有独立来源（source=user/manual/...）允许；其余视为来源不完整。
        """
        if not isinstance(entry, dict):
            return Verdict(False, R_MISSING)
        src = str(entry.get("source") or "").strip().lower()
        ids = _ids(entry.get("memory_ids"))
        for x in _ids(extra_ids):
            if x not in ids:
                ids.append(x)
        if not ids:
            if src in INDEPENDENT_SOURCES or src in PROFILE_NATIVE_SOURCES:
                return Verdict(True)
            return Verdict(False, R_MISSING)
        try:
            rows = self._rows(ids)
        except Exception:  # noqa: BLE001 查询失败不得放宽
            return Verdict(False, R_ERROR, list(ids))
        for mid in ids:
            row = rows.get(mid)
            if row is None:
                return Verdict(False, R_MISSING, [mid])
            v = self.check_memory(row)
            if not v.allowed:
                return Verdict(False, v.reason, v.blocked_ids or [mid])
        return Verdict(True)


def check_entry(entry: Any, policy: Optional[ProvenancePolicy], *,
                extra_ids: Optional[Iterable[str]] = None) -> Verdict:
    """policy 为 None 时的严格默认：有来源就要求可解析，无来源只允许独立来源。"""
    if policy is None:
        if not isinstance(entry, dict):
            return Verdict(False, R_MISSING)
        ids = _ids(entry.get("memory_ids")) + _ids(extra_ids)
        src = str(entry.get("source") or "").strip().lower()
        if not ids:
            return Verdict(True) if src in INDEPENDENT_SOURCES else Verdict(False, R_MISSING)
        return Verdict(False, R_ERROR, ids)
    return policy.check(entry, extra_ids=extra_ids)
