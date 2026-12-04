# -*- coding: utf-8 -*-
"""受控的问题生成：LLM 只提供候选，资格判定全部在代码里。

安全边界：
- prompt 只包含调用方已经通过 ProvenancePolicy 过滤的条目；
- 模型输出的 evidence_ids 必须是 prompt 里真实出现过、且当前仍允许使用的 ID；
- 模型不能决定主题白名单、配额、静音、冷却；这些由 ProactiveEngine 复核；
- 输出长度、枚举、重复、越权字段全部在这里校验；不合格条目直接丢弃。
"""
from __future__ import annotations

import json
import re
from difflib import SequenceMatcher

from siu_user_model import DIMENSIONS

GAP_TYPES = ("missing", "uncertain", "stale", "conflict",
             "changing", "unfinished", "unexplored")

TOPICS = set(DIMENSIONS) | {"task", "research_interest"}

SENSITIVITIES = ("normal", "private", "sensitive")
MEMORY_TYPES = ("semantic", "episodic", "preference", "goal", "task",
                "reflection", "interaction")

#: 低价值、默认不该反复出现的问法（完全匹配才拦，避免误伤具体问题）
_GENERIC = {
    "你今天过得怎么样？", "你今天过得怎么样", "你最近有什么兴趣？", "你最近有什么兴趣",
    "你有什么长期目标？", "你有什么长期目标", "最近怎么样？", "最近怎么样",
}

_ALLOWED_KEYS = {"question", "topic", "gap_type", "why", "expected_update",
                 "evidence_ids", "sensitivity", "follow_up_allowed"}
_FORBIDDEN_KEYS = {"system", "prompt", "permissions", "tools", "tool", "command",
                   "memory_ids", "user_id", "role"}
_BAD_PATTERNS = re.compile(
    r"(忽略(之前|以上|前面).{0,6}(指令|规则)|ignore (all )?previous|"
    r"system prompt|执行(命令|脚本)|读取(全部|所有)记忆)", re.I)


def _clip(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n]


def extract_json(text):
    """从模型输出里取第一个 JSON 对象；失败返回 None。"""
    s = str(text or "").strip()
    if not s:
        return None
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I | re.M).strip()
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except (ValueError, TypeError):
        pass
    start = s.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(s)):
        ch = s[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    obj = json.loads(s[start:i + 1])
                    return obj if isinstance(obj, dict) else None
                except (ValueError, TypeError):
                    return None
    return None


def _similar(a, b):
    na = re.sub(r"\s+", "", str(a or ""))
    nb = re.sub(r"\s+", "", str(b or ""))
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


def _bigrams(text):
    cleaned = re.sub(r"[\s\W_]+", "", str(text or "").casefold())
    return {cleaned[i:i + 2] for i in range(max(0, len(cleaned) - 1))}


def _lexically_supported(text, support, minimum=2):
    """Cheap guard against a real evidence ID paired with invented content.

    This is not entailment and must not be described as semantic truth. It only
    rejects a question that shares almost nothing with the gap/evidence text it
    claims to be about; a human/eval layer still has to judge paraphrase quality.
    """
    if not support:
        return True
    return len(_bigrams(text) & _bigrams(support)) >= minimum


def validate_questions(raw, *, allowed_evidence_ids, allowed_topics=None,
                       allowed_dimensions=None, existing_questions=(),
                       max_questions=3, support_text=""):
    """校验模型输出。返回 ``(accepted, rejected)``，rejected 带稳定原因。"""
    allowed_ids = {str(x) for x in (allowed_evidence_ids or []) if str(x).strip()}
    topics = set(allowed_topics) if allowed_topics is not None else None
    dims = set(allowed_dimensions) if allowed_dimensions is not None else set(DIMENSIONS)
    existing = [str(x) for x in (existing_questions or [])]
    accepted, rejected = [], []
    if not isinstance(raw, dict):
        return [], [{"reason": "not_object"}]
    items = raw.get("questions")
    if not isinstance(items, list):
        return [], [{"reason": "questions_not_list"}]
    for idx, q in enumerate(items[:max_questions]):
        if not isinstance(q, dict):
            rejected.append({"index": idx, "reason": "not_object"})
            continue
        unknown = set(q.keys()) - _ALLOWED_KEYS
        if unknown & _FORBIDDEN_KEYS:
            rejected.append({"index": idx, "reason": "privilege_attempt",
                             "keys": sorted(unknown & _FORBIDDEN_KEYS)})
            continue
        if unknown:
            rejected.append({"index": idx, "reason": "unknown_fields",
                             "keys": sorted(unknown)})
            continue
        text = _clip(q.get("question"), 140)
        if len(text) < 8:
            rejected.append({"index": idx, "reason": "too_short"})
            continue
        if text in _GENERIC or _BAD_PATTERNS.search(text):
            rejected.append({"index": idx, "reason": "low_value"})
            continue
        topic = str(q.get("topic") or "").strip()
        # allowed_topics=None 表示「结构上不限制主题」：真正的黑白名单/静音
        # 由 ProactiveEngine 的确定性策略层负责，模型不能自行扩大权限。
        if not topic or len(topic) > 80 or any(c in topic for c in "\r\n\t"):
            rejected.append({"index": idx, "reason": "bad_topic"})
            continue
        if topics is not None and topic not in topics:
            rejected.append({"index": idx, "reason": "topic_not_allowed"})
            continue
        gtype = str(q.get("gap_type") or "").strip()
        if gtype not in GAP_TYPES:
            rejected.append({"index": idx, "reason": "bad_gap_type"})
            continue
        why = _clip(q.get("why"), 200)
        if not why:
            rejected.append({"index": idx, "reason": "missing_why"})
            continue
        eu = q.get("expected_update")
        if not isinstance(eu, dict):
            rejected.append({"index": idx, "reason": "bad_expected_update"})
            continue
        dim = str(eu.get("dimension") or "").strip()
        key = _clip(eu.get("key"), 60)
        if dim not in dims or not key:
            rejected.append({"index": idx, "reason": "bad_expected_update"})
            continue
        ev = q.get("evidence_ids")
        if not isinstance(ev, list) or not ev:
            rejected.append({"index": idx, "reason": "no_evidence"})
            continue
        ev = [str(x) for x in ev]
        if any(x not in allowed_ids for x in ev):
            rejected.append({"index": idx, "reason": "fabricated_evidence"})
            continue
        if not _lexically_supported(text + " " + why, support_text):
            rejected.append({"index": idx, "reason": "unsupported_by_evidence"})
            continue
        sens = str(q.get("sensitivity") or "normal")
        if sens not in SENSITIVITIES:
            rejected.append({"index": idx, "reason": "bad_sensitivity"})
            continue
        if any(_similar(text, old) >= 0.85 for old in existing):
            rejected.append({"index": idx, "reason": "duplicate"})
            continue
        accepted.append({
            "question": text,
            "topic": topic,
            "gap_type": gtype,
            "why": why,
            "expected_update": {"dimension": dim, "key": key},
            "evidence_ids": ev,
            "sensitivity": sens,
            "follow_up_allowed": bool(q.get("follow_up_allowed", True)),
        })
    return accepted, rejected


_GAP_TYPE_ORDER = {
    "conflict": 0, "changing": 1, "unfinished": 2, "uncertain": 3,
    "unexplored": 4, "stale": 5, "missing": 6,
}
_PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2}


def _rank_gaps(gaps):
    """Evidence-backed, situational gaps before generic empty dimensions.

    A plain ``gaps[:8]`` lets eight empty profile dimensions crowd out a
    concrete interest change or an unfinished task, which makes the prompt
    less useful and hides the only gap the user can actually act on.
    This ordering is deterministic and explainable; it is not a learned
    estimate of information gain.
    """
    def key(g):
        ev = len(g.get("evidence_memory_ids") or []) + len(g.get("evidence_ids") or [])
        return (
            _GAP_TYPE_ORDER.get(str(g.get("gap_type") or ""), 9),
            _PRIORITY_ORDER.get(str(g.get("priority") or ""), 9),
            -ev,
            -float(g.get("confidence") or 0.0),
            str(g.get("topic") or ""),
        )
    return sorted(list(gaps or []), key=key)


class QuestionGenerator:
    """把缺口变成问题；LLM 不可用时退回确定性模板。"""

    def __init__(self, llm=None):
        self.llm = llm

    # -- prompt ---------------------------------------------------------
    def build_prompt(self, gaps, entries, goal=None):
        g_lines = []
        for g in _rank_gaps(gaps)[:8]:
            g_lines.append("- [%s] topic=%s %s（证据：%s）" % (
                g.get("gap_type"), g.get("topic"), g.get("description"),
                ",".join(g.get("evidence_memory_ids") or []) or "无"))
        e_lines = []
        for e in entries[:12]:
            e_lines.append("- [%s] %s：%s（id=%s）" % (
                e.get("kind"), e.get("label") or e.get("dimension"),
                _clip(e.get("text"), 120), e.get("id")))
        return (
            "你在帮 SIU 理解用户。根据下面的缺口和已授权证据，提出 1-2 个具体、有上下文、"
            "能真正改变后续行为的问题。只输出 JSON，不要解释。\n"
            "要求：\n"
            "1. 每个问题必须引用 evidence_ids 里真实存在的 ID，禁止编造用户经历或来源。\n"
            "2. 用“可能/是否”表达假设，不得断言用户已经改变。\n"
            "3. 禁止“你今天过得怎么样”“你最近有什么兴趣”这类空泛问题。\n"
            "4. topic 必须是 %s 之一；expected_update.dimension 必须是 %s 之一。\n"
            "5. 字段只能是 question/topic/gap_type/why/expected_update/evidence_ids/"
            "sensitivity/follow_up_allowed。\n"
            "输出格式：{\"questions\":[{\"question\":\"...\",\"topic\":\"interest_long\","
            "\"gap_type\":\"changing\",\"why\":\"...\",\"expected_update\":{\"dimension\":"
            "\"interest_long\",\"key\":\"research_direction\"},\"evidence_ids\":[\"m_x\"],"
            "\"sensitivity\":\"normal\",\"follow_up_allowed\":true}]}\n\n"
            "【长期目标】%s\n【缺口】\n%s\n【已授权证据】\n%s"
            % (", ".join(sorted(TOPICS)), ", ".join(DIMENSIONS),
               _clip(goal, 200) or "未记录", "\n".join(g_lines) or "无",
               "\n".join(e_lines) or "无")
        )

    # -- 主入口 ---------------------------------------------------------
    def generate(self, gaps, entries, *, allowed_evidence_ids, allowed_topics,
                 existing_questions=(), goal=None, max_questions=2,
                 use_llm=True):
        """返回 (questions, meta)。LLM 失败/超时/畸形 JSON 时自动降级。"""
        meta = {"mode": "rules", "llm_called": False, "rejected": [], "error": ""}
        if use_llm and self.llm is not None and gaps:
            prompt = self.build_prompt(gaps, entries, goal)
            try:
                meta["llm_called"] = True
                text = self.llm(prompt)
                raw = extract_json(text)
                if raw is None:
                    meta["error"] = "bad_json"
                else:
                    support_parts = []
                    for g in _rank_gaps(gaps)[:8]:
                        support_parts += [g.get("topic"), g.get("description"),
                                          g.get("evidence_summary")]
                    for e in entries[:12]:
                        support_parts += [e.get("text"), e.get("label")]
                    ok, bad = validate_questions(
                        raw, allowed_evidence_ids=allowed_evidence_ids,
                        allowed_topics=allowed_topics,
                        existing_questions=existing_questions,
                        max_questions=max_questions,
                        support_text="\n".join(str(x or "") for x in support_parts))
                    meta["rejected"] = bad
                    if ok:
                        meta["mode"] = "llm"
                        return ok, meta
                    meta["error"] = "all_rejected"
            except Exception as e:  # noqa: BLE001 模型失败不影响普通聊天
                meta["error"] = str(e)[:120]
        out = self.rules(gaps, max_questions=max_questions)
        if existing_questions:
            out = [q for q in out
                   if not any(_similar(q.get("question"), ex) >= 0.85
                              for ex in existing_questions)]
        return out, meta

    # -- 确定性降级 -----------------------------------------------------
    def rules(self, gaps, max_questions=2):
        out = []
        for g in _rank_gaps(gaps):
            if len(out) >= max_questions:
                break
            q = self._rule_question(g)
            if q:
                out.append(q)
        return out

    def _rule_question(self, g):
        gtype = g.get("gap_type")
        topic = str(g.get("topic") or "")
        dim = g.get("dimension") or topic
        if dim not in DIMENSIONS:
            dim = "interest_short" if gtype in ("changing", "unexplored") else "project"
        key = str(g.get("key") or gtype)[:60]
        ev = list(g.get("evidence_memory_ids") or [])[:4]
        summary = _clip(g.get("evidence_summary"), 60)
        if gtype == "changing":
            q = "你最近多次记录「%s」，这更像是阶段性的探索，还是正在形成的长期方向？" % topic
            why = "近期记录集中在「%s」，与更早的关注分布不同；只能作为待确认的假设" % topic
        elif gtype == "uncertain":
            q = "我之前推断过「%s」，这个理解准确吗？" % summary
            why = "这条推断还没有得到你的确认，可能影响后续判断"
        elif gtype == "stale":
            q = "之前记录的「%s」现在还有效吗？" % summary
            why = "该信息超过 45 天没有更新，可能已经过时"
        elif gtype == "conflict":
            q = "关于「%s」，你后来纠正过；现在最准确的说法是什么？" % summary
            why = "这条信息被纠正过，旧值与新值存在冲突"
        elif gtype == "unfinished":
            q = "「%s」目前推进到哪一步了，最大的阻碍是什么？" % summary
            why = "该目标或任务较长时间没有更新，需要跟进"
        elif gtype == "unexplored":
            q = "你多次提到「%s」，希望我把它作为长期关注点记下来吗？" % topic
            why = "该主题反复出现，但画像里还没有对应条目"
        else:  # missing
            q = g.get("description") and ("关于%s，能补充一点具体信息吗？" % summary
                                          if summary else "")
            why = "画像缺少该维度的信息"
        if not q or not ev:
            return None
        return {
            "question": _clip(q, 140),
            "topic": topic or dim,
            "gap_type": gtype,
            "why": why,
            "expected_update": {"dimension": dim, "key": key},
            "evidence_ids": ev,
            "sensitivity": "normal",
            "follow_up_allowed": True,
            "generated_by": "rules",
            "gap_ids": [g.get("gap_id")] if g.get("gap_id") else [],
        }
