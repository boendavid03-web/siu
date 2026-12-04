# -*- coding: utf-8 -*-
"""SIU 2.2.1 review regressions: recursive provenance, dedupe, crash recovery.

All data is synthetic and stays inside a temporary SQLite database.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta

from siu_context.provenance import ProvenancePolicy
from siu_memory import MemoryStore
from siu_proactive import ProactiveEngine
from siu_understanding import UnderstandingService
from siu_understanding.question_generator import validate_questions
from siu_user_model import UserModelStore


class _AllowAll:
    def allows(self, item, *, local=False):
        return True


def _make():
    d = tempfile.mkdtemp(prefix="siu_221_")
    db = os.path.join(d, "memory.db")
    mem = MemoryStore(db, "u1")
    um = UserModelStore(db, "u1")
    pe = ProactiveEngine(db, "u1", um, mem)
    return db, mem, um, pe


class TestRecursiveProvenance(unittest.TestCase):
    def test_derived_memory_blocked_when_parent_disabled(self):
        db, mem, um, _ = _make()
        a = mem.add("semantic", "合成父记忆 A")["memory_id"]
        d = mem.add(
            "semantic", "合成派生记忆 D", source="proactive", dedupe=False,
            structured={"provenance": {"origin": "model_inference",
                                       "parents": [a]}},
        )["memory_id"]
        e = mem.add(
            "semantic", "合成二次派生 E", source="proactive", dedupe=False,
            structured={"provenance": {"origin": "model_inference",
                                       "parents": [d]}},
        )["memory_id"]
        pol = ProvenancePolicy(mem, privacy=_AllowAll())
        self.assertTrue(pol.check_memory(mem.get(d)).allowed)
        self.assertTrue(pol.check_memory(mem.get(e)).allowed)

        mem.set_usage(a, False)
        pol2 = ProvenancePolicy(mem, privacy=_AllowAll())
        self.assertFalse(pol2.check_memory(mem.get(d)).allowed)
        self.assertFalse(pol2.check_memory(mem.get(e)).allowed)
        # A profile entry only citing the derived row must also fail.
        um.upsert("interest_long", "synthetic", "派生画像", source="inferred",
                  memory_ids=[e], confirmed=False)
        entry = next(x for x in um.list("interest_long")["items"]
                     if x.get("key") == "synthetic")
        self.assertFalse(pol2.check(entry).allowed)

    def test_missing_parent_and_cycle_fail_closed(self):
        db, mem, _, _ = _make()
        missing = mem.add(
            "semantic", "缺少父来源", source="proactive", dedupe=False,
            structured={"provenance": {"origin": "model_inference",
                                       "parents": ["m_missing"]}},
        )["memory_id"]
        pol = ProvenancePolicy(mem, privacy=_AllowAll())
        self.assertFalse(pol.check_memory(mem.get(missing)).allowed)

        a = mem.add("semantic", "环 A", dedupe=False)["memory_id"]
        b = mem.add(
            "semantic", "环 B", dedupe=False,
            structured={"provenance": {"origin": "model_inference",
                                       "parents": [a]}},
        )["memory_id"]
        mem.update(a, structured={"provenance": {"origin": "model_inference",
                                                 "parents": [b]}})
        pol2 = ProvenancePolicy(mem, privacy=_AllowAll())
        self.assertFalse(pol2.check_memory(mem.get(b)).allowed)

    def test_duplicate_merges_new_lineage(self):
        db, mem, _, _ = _make()
        a = mem.add("semantic", "父来源 A")["memory_id"]
        b = mem.add("semantic", "父来源 B")["memory_id"]
        first = mem.add(
            "semantic", "同一段派生内容", source="proactive",
            structured={"provenance": {"origin": "model_inference",
                                       "parents": [a]}},
        )["memory_id"]
        again = mem.add(
            "semantic", "同一段派生内容", source="proactive",
            structured={"provenance": {"origin": "model_inference",
                                       "parents": [b]}},
        )["memory_id"]
        self.assertEqual(first, again)
        self.assertEqual(set(mem.get(first)["structured_data"]["provenance"]["parents"]),
                         {a, b})
        mem.set_usage(b, False)
        pol = ProvenancePolicy(mem, privacy=_AllowAll())
        self.assertFalse(pol.check_memory(mem.get(first)).allowed)

    def test_dedupe_does_not_reuse_disabled_or_change_sensitivity(self):
        db, mem, _, _ = _make()
        a = mem.add("semantic", "完全相同的合成文本", sensitivity="normal")["memory_id"]
        mem.set_usage(a, False)
        fresh = mem.add("semantic", "完全相同的合成文本", sensitivity="normal")["memory_id"]
        self.assertNotEqual(a, fresh)
        self.assertTrue(mem.get(fresh)["usage_enabled"])

        private = mem.add("semantic", "另一段合成文本", sensitivity="private")["memory_id"]
        normal = mem.add("semantic", "另一段合成文本", sensitivity="normal")["memory_id"]
        self.assertNotEqual(private, normal)


class TestRecoveryAndIdempotency(unittest.TestCase):
    def test_stale_answering_is_recovered(self):
        db, mem, um, pe = _make()
        q = pe.add_candidates([{
            "question": "合成崩溃恢复问题", "why": "测试", "topic": "synthetic",
            "expected_update": {"dimension": "interest_long", "key": "synthetic"},
            "type": "understanding", "score": 0.5, "score_parts": {},
        }])[0]
        self.assertTrue(pe.claim_answer(q["id"]))
        old = (datetime.now() - timedelta(minutes=30)).replace(microsecond=0).isoformat()
        conn = sqlite3.connect(db)
        conn.execute("UPDATE proactive_questions SET claimed_at = ? WHERE qid = ?",
                     (old, q["id"]))
        conn.commit()
        conn.close()

        pe2 = ProactiveEngine(db, "u1", um, mem)
        self.assertEqual(pe2.get_question(q["id"])["status"], "pending")
        self.assertTrue(pe2.claim_answer(q["id"]))

    def test_same_external_id_is_idempotent(self):
        db, mem, _, _ = _make()
        first = mem.add("semantic", "外部幂等一", source="proactive",
                        external_id="proactive:q1:0", dedupe=False)
        second = mem.add("semantic", "外部幂等二", source="proactive",
                         external_id="proactive:q1:0", dedupe=False)
        self.assertEqual(first["memory_id"], second["memory_id"])
        rows = mem.list(limit=20)["items"]
        self.assertEqual(len([r for r in rows
                              if r.get("external_id") == "proactive:q1:0"]), 1)


class TestPersistenceFailureVisibility(unittest.TestCase):
    def _service(self):
        db, mem, um, pe = _make()
        svc = UnderstandingService(db, "u1", engine=pe, user_model=um,
                                   memory_store=mem, llm=None)
        svc.update_settings({"mode": "rules", "auto_extract": True,
                             "auto_save": True, "require_confirm": False})
        q = pe.add_candidates([{
            "question": "合成保存失败问题", "why": "测试", "topic": "synthetic",
            "expected_update": {"dimension": "interest_long", "key": "synthetic"},
            "type": "understanding", "score": 0.5, "score_parts": {},
        }])[0]
        return db, mem, um, pe, svc, q

    def test_memory_write_failure_is_not_reported_as_saved(self):
        db, mem, um, pe, svc, q = self._service()
        svc.extractor.extract = lambda *a, **k: {
            "memory_candidates": [{"type": "semantic", "content": "合成失败记忆",
                                   "explicit": True}],
            "profile_candidates": [],
        }
        original = mem.add

        def boom(*args, **kwargs):
            raise sqlite3.OperationalError("synthetic disk full")

        mem.add = boom
        try:
            res = svc.answer(q["id"], "合成回答", ProvenancePolicy(mem, privacy=_AllowAll()))
        finally:
            mem.add = original
        self.assertFalse(res["saved"])
        self.assertEqual(res["status"], "save_failed")
        self.assertTrue(res["errors"])
        self.assertEqual(pe.get_question(q["id"])["status"], "pending")

    def test_profile_write_failure_keeps_question_retryable(self):
        db, mem, um, pe, svc, q = self._service()
        svc.extractor.extract = lambda *a, **k: {
            "memory_candidates": [{"type": "semantic", "content": "合成成功记忆",
                                   "explicit": True}],
            "profile_candidates": [{"dimension": "interest_long", "key": "synthetic",
                                    "value": "合成画像", "explicit": True}],
        }
        original = um.upsert

        def boom(*args, **kwargs):
            raise sqlite3.OperationalError("synthetic profile lock")

        um.upsert = boom
        try:
            res = svc.answer(q["id"], "合成回答", ProvenancePolicy(mem, privacy=_AllowAll()))
        finally:
            um.upsert = original
        self.assertFalse(res["saved"])
        self.assertEqual(res["status"], "save_failed")
        self.assertEqual(pe.get_question(q["id"])["status"], "pending")

    def test_blocked_gap_text_is_redacted_in_state(self):
        db, mem, um, pe, svc, _ = self._service()
        mid = mem.add("semantic", "合成敏感缺口来源 Z9X8")["memory_id"]
        svc.gaps.upsert({
            "gap_type": "changing", "topic": "Z9X8", "dimension": "interest_long",
            "key": "z9x8", "description": "合成敏感缺口描述 Z9X8",
            "evidence_ids": [mid], "evidence_memory_ids": [mid],
            "evidence_summary": "合成敏感摘要 Z9X8", "priority": "P1",
            "confidence": 0.8,
        })
        mem.set_usage(mid, False)
        state = svc.state(ProvenancePolicy(mem, privacy=_AllowAll()))
        row = next(g for g in state["gaps"] if g["topic"] == "Z9X8")
        self.assertFalse(row["evidence_available"])
        self.assertTrue(row["blocked"])
        self.assertNotIn("Z9X8", row["description"] + row["evidence_summary"])


class TestQuestionQualityGuards(unittest.TestCase):
    @staticmethod
    def _raw(question, why="合成测试"):
        return {"questions": [{
            "question": question, "topic": "世界模型", "gap_type": "changing",
            "why": why,
            "expected_update": {"dimension": "interest_long", "key": "world_model"},
            "evidence_ids": ["m_allowed"], "sensitivity": "normal",
            "follow_up_allowed": True,
        }]}

    def test_real_id_with_invented_content_is_rejected(self):
        ok, bad = validate_questions(
            self._raw("你养的三只猫最近还生病吗？", "从记录推断"),
            allowed_evidence_ids=["m_allowed"],
            support_text="近两周世界模型论文记录增多，可能从行人跟踪转向世界模型")
        self.assertEqual(ok, [])
        self.assertEqual(bad[0]["reason"], "unsupported_by_evidence")

    def test_supported_question_passes(self):
        ok, bad = validate_questions(
            self._raw("你最近记录的世界模型论文，是阶段性探索还是长期方向？",
                      "近期世界模型记录增多"),
            allowed_evidence_ids=["m_allowed"],
            support_text="近两周世界模型论文记录增多，可能从行人跟踪转向世界模型")
        self.assertEqual(bad, [])
        self.assertEqual(len(ok), 1)

    def test_topic_variants_match_but_unrelated_do_not(self):
        self.assertTrue(ProactiveEngine.topic_matches("世界模型", "世界 模型"))
        self.assertTrue(ProactiveEngine.topic_matches("World Model", "world-model"))
        self.assertFalse(ProactiveEngine.topic_matches("世界模型", "行人跟踪"))


if __name__ == "__main__":
    unittest.main()
