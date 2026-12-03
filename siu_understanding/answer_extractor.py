# -*- coding: utf-8 -*-
"""回答理解：把自然语言回答拆成受控的结构化更新候选。

原则：
- 不确定表达（“还没确定 / 可能 / 暂时 / 不太确定”）不能写成确定事实；
- 用户明确表达、模型推断、临时状态分开标记；
- 返回的只是候选，真正落库由 service 在策略层决定；
- 模型不能编造记忆 ID；所有来源都来自问题本身的证据与本次回答。
"""
from __future__ import annotations

import re

from siu_user_model import DIMENSIONS

MEMORY_TYPES = ("semantic", "episodic", "preference", "goal", "task",
                "reflection", "interaction")
SENSITIVITIES = ("normal", "private", "sensitive")

_UNCERTAIN = re.compile(
    r"(还没|还没有|没想好|不确定|说不准|不太确定|可能|也许|大概|暂时|目前还|先看看|"
    r"不一定|尚未|待定|有点犹豫|还在考虑|还在探索)")
_NEGATION = re.compile(r"(不是|并不|没有|不想|不打算|不再|不准备)")
_TEMPORARY = re.compile(r"(最近|这阵子|这段时间|目前|暂时|眼下|近期)")

_ALLOWED = {"memory_candidates", "profile_candidates", "resolved_gaps",
            "remaining_gaps", "conflicts", "follow_up_candidate"}


def uncertainty(text):
    """返回 (is_uncertain, is_temporary, is_negated)。启发式，不宣称是概率。"""
    s = str(text or "")
    return bool(_UNCERTAIN.search(s)), bool(_TEMPORARY.search(s)), bool(_NEGATION.search(s))


def _clip(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n]


def _num(v, default=0.5):
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return default


class AnswerExtractor:
    def __init__(self, llm=None):
        self.llm = llm

    def build_prompt(self, question, answer, allowed_evidence_ids, dimension, key):
        return (
            "把用户对主动提问的回答拆成结构化更新。只输出 JSON。\n"
            "规则：\n"
            "1. 不确定表达（还没确定/可能/暂时）不得写成确定事实，confirmed 必须为 false。\n"
            "2. 不得编造用户没说过的内容，不得新增 evidence_ids。\n"
            "3. profile_candidates 的 dimension 必须是 %s 之一。\n"
            "4. 输出：{\"memory_candidates\":[{\"type\":\"semantic\",\"content\":\"...\","
            "\"sensitivity\":\"normal\",\"explicit\":true,\"confidence\":0.7}],"
            "\"profile_candidates\":[{\"dimension\":\"interest_long\",\"key\":\"...\","
            "\"value\":\"...\",\"explicit\":true,\"confidence\":0.7,"
            "\"temporary\":false}],\"resolved_gaps\":[],\"remaining_gaps\":[],"
            "\"conflicts\":[],\"follow_up_candidate\":null}\n\n"
            "【问题】%s\n【默认更新目标】dimension=%s key=%s\n【证据 ID】%s\n【回答】%s"
            % (", ".join(DIMENSIONS), _clip(question, 200), dimension, key,
               ",".join(allowed_evidence_ids or []), _clip(answer, 800))
        )

    def extract(self, question, answer, *, allowed_evidence_ids=(), dimension=None,
                key=None, use_llm=True, max_items=3):
        answer = "" if answer is None else str(answer)
        meta = {"mode": "rules", "llm_called": False, "error": ""}
        if use_llm and self.llm is not None and answer.strip():
            try:
                meta["llm_called"] = True
                raw = self._call(self.build_prompt(question, answer,
                                                   allowed_evidence_ids, dimension, key))
                if isinstance(raw, dict):
                    out = self._validate(raw, answer, allowed_evidence_ids,
                                         dimension, key, max_items)
                    if out["memory_candidates"] or out["profile_candidates"]:
                        out["_meta"] = dict(meta, mode="llm")
                        return out
                    meta["error"] = "no_valid_candidates"
                else:
                    meta["error"] = "bad_json"
            except Exception as e:  # noqa: BLE001
                meta["error"] = str(e)[:120]
        out = self._fallback(answer, dimension, key, max_items)
        out["_meta"] = meta
        return out

    def _call(self, prompt):
        from .question_generator import extract_json
        return extract_json(self.llm(prompt))

    # ------------------------------------------------------------------
    def _fallback(self, answer, dimension, key, max_items):
        text = _clip(answer, 400)
        unc, temp, neg = uncertainty(text)
        dim = dimension if dimension in DIMENSIONS else "idea"
        mtype = "semantic"
        if dim in ("goal_long", "goal_short"):
            mtype = "goal"
        elif dim in ("interest_long", "interest_short", "idea"):
            mtype = "semantic"
        elif dim in ("habit", "interaction_pref", "skill"):
            mtype = "preference"
        mem = []
        if text:
            mem.append({
                "type": mtype, "content": text, "sensitivity": "normal",
                "explicit": not unc, "confidence": 0.45 if unc else 0.75,
            })
        prof = []
        if text and key:
            prof.append({
                "dimension": dim, "key": str(key)[:60], "value": text,
                "explicit": not unc, "confidence": 0.4 if unc else 0.8,
                "temporary": bool(temp or unc), "negated": neg,
            })
        return {
            "memory_candidates": mem[:max_items],
            "profile_candidates": prof[:max_items],
            "resolved_gaps": [],
            "remaining_gaps": [],
            "conflicts": [],
            "follow_up_candidate": None,
        }

    def _validate(self, raw, answer, allowed_evidence_ids, dimension, key, max_items):
        allowed = {str(x) for x in (allowed_evidence_ids or [])}
        unc, temp, neg = uncertainty(answer)
        mem_out, prof_out = [], []
        for m in (raw.get("memory_candidates") or [])[:max_items]:
            if not isinstance(m, dict):
                continue
            content = _clip(m.get("content"), 400)
            mtype = str(m.get("type") or "")
            if len(content) < 2 or mtype not in MEMORY_TYPES:
                continue
            # 模型不能给记忆指定来源 ID；来源由本次问题证据决定。
            mem_out.append({
                "type": mtype, "content": content,
                "sensitivity": (str(m.get("sensitivity") or "normal")
                                if str(m.get("sensitivity") or "normal") in SENSITIVITIES
                                else "normal"),
                "explicit": bool(m.get("explicit")) and not unc,
                "confidence": min(_num(m.get("confidence"), 0.6), 0.6 if unc else 0.95),
            })
        for p in (raw.get("profile_candidates") or [])[:max_items]:
            if not isinstance(p, dict):
                continue
            dim = str(p.get("dimension") or "")
            val = _clip(p.get("value"), 400)
            k = _clip(p.get("key"), 60)
            if dim not in DIMENSIONS or not val or not k:
                continue
            explicit = bool(p.get("explicit")) and not unc
            prof_out.append({
                "dimension": dim, "key": k, "value": val,
                "explicit": explicit,
                "confidence": min(_num(p.get("confidence"), 0.6), 0.5 if unc else 0.95),
                "temporary": bool(p.get("temporary")) or unc or temp,
                "negated": neg,
            })
        # 模型没有给出任何可用候选时，退回确定性提取（避免“回答丢失”）
        if not mem_out and not prof_out:
            return self._fallback(answer, dimension, key, max_items)
        resolved = [str(x) for x in (raw.get("resolved_gaps") or [])][:10]
        remaining = [str(x) for x in (raw.get("remaining_gaps") or [])][:10]
        conflicts = [str(x) for x in (raw.get("conflicts") or [])][:5]
        follow = raw.get("follow_up_candidate")
        follow_out = None
        if isinstance(follow, dict) and follow.get("question"):
            q = _clip(follow.get("question"), 140)
            ev = [str(x) for x in (follow.get("evidence_ids") or [])]
            if len(q) >= 8 and ev and all(x in allowed for x in ev):
                follow_out = {
                    "question": q,
                    "topic": str(follow.get("topic") or dimension or ""),
                    "gap_type": (str(follow.get("gap_type"))
                                 if str(follow.get("gap_type")) in
                                 ("missing", "uncertain", "stale", "conflict",
                                  "changing", "unfinished", "unexplored")
                                 else "uncertain"),
                    "why": _clip(follow.get("why"), 200),
                    "expected_update": {"dimension": dimension, "key": key},
                    "evidence_ids": ev,
                }
        return {
            "memory_candidates": mem_out,
            "profile_candidates": prof_out,
            "resolved_gaps": resolved,
            "remaining_gaps": remaining,
            "conflicts": conflicts,
            "follow_up_candidate": follow_out,
        }
