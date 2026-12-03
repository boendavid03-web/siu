# -*- coding: utf-8 -*-
"""ProactiveEngine 单元测试（契约 §3）。

运行（项目根目录）::

    python \
        -m unittest tests.test_proactive_engine -v
"""

import os
import sys
import tempfile
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from siu_user_model import UserModelStore  # noqa: E402
from siu_proactive import ProactiveEngine, WEIGHTS  # noqa: E402

NOON = datetime(2026, 12, 3, 12, 0, 0)
PARTS_KEYS = {"relevance", "gain", "time", "help", "cost", "privacy", "answered"}


class FakeMemoryStore:
    """按契约 §1.2 方法名 duck-typing 的假记忆引擎（不依赖 siu_memory 包）。"""

    def __init__(self, items=None):
        self.items = list(items or [])
        self.added = []

    def list(self, *, types=None, status="active", limit=100, offset=0,
             since=None, until=None, q=None):
        items = self.items
        if types:
            items = [i for i in items if i.get("memory_type") in types]
        return {"items": list(items), "total": len(items)}

    def search(self, query, *, types=None, since=None, until=None, limit=20,
               token_budget=1200, include_superseded=False):
        return {"items": [], "total": 0, "tokens_used": 0,
                "truncated": False, "strategy": "like"}

    def add(self, memory_type, content, *, structured=None, source="chat",
            external_id=None, importance=0.5, confidence=0.7, sensitivity="normal",
            entities=None, supersedes=None, dedupe=True):
        row = {
            "memory_id": "m_fake_%d" % (len(self.added) + 1),
            "memory_type": memory_type,
            "content": content,
            "source": source,
            "entities": entities,
            "structured": structured,
        }
        self.added.append(row)
        return row


def _make_engine(db_path, user_id, memory=None, model=None):
    um = model or UserModelStore(db_path, user_id)
    return ProactiveEngine(db_path, user_id, um, memory), um


class TestProactiveEngine(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="siu_pa_test_")
        self.db = os.path.join(self.dir, "proactive_test.db")

    # -- 评分结构 ------------------------------------------------------------

    def test_candidate_score_parts_complete(self):
        pe, _ = _make_engine(self.db, "user_a", FakeMemoryStore())
        cands = pe.generate_candidates(now=NOON)
        self.assertTrue(cands)
        for c in cands:
            self.assertEqual(set(c["score_parts"].keys()), PARTS_KEYS)
            self.assertIn("id", c)
            self.assertIn("expected_update", c)
            # 评分按契约权重可复算
            p = c["score_parts"]
            expected = (
                WEIGHTS["relevance"] * p["relevance"]
                + WEIGHTS["gain"] * p["gain"]
                + WEIGHTS["time"] * p["time"]
                + WEIGHTS["help"] * p["help"]
                - WEIGHTS["cost"] * p["cost"]
                - WEIGHTS["privacy"] * p["privacy"]
                - WEIGHTS["answered"] * p["answered"]
            )
            self.assertAlmostEqual(c["score"], round(max(0.0, min(1.0, expected)), 4))

    # -- 每日配额：配额=1 时第二次返回 None -----------------------------------

    def test_daily_quota_exhausted(self):
        pe, _ = _make_engine(self.db, "user_a", FakeMemoryStore())
        pe.update_settings({"max_per_day": 1})

        first = pe.select_next(now=NOON)
        self.assertIsNotNone(first["candidate"])
        self.assertEqual(first["reason"], "ok")

        second = pe.select_next(now=NOON)
        self.assertIsNone(second["candidate"])
        self.assertEqual(second["reason"], "daily_quota_exhausted")

    # -- 静默时段（含跨午夜 23:00-07:00）------------------------------------

    def test_quiet_hours_cross_midnight(self):
        pe, _ = _make_engine(self.db, "user_a", FakeMemoryStore())
        pe.update_settings({"quiet_start": "23:00", "quiet_end": "07:00"})

        late = pe.select_next(now=datetime(2026, 12, 3, 23, 30))
        self.assertIsNone(late["candidate"])
        self.assertEqual(late["reason"], "quiet_hours")

        dawn = pe.select_next(now=datetime(2026, 12, 3, 6, 30))
        self.assertIsNone(dawn["candidate"])
        self.assertEqual(dawn["reason"], "quiet_hours")

        noon = pe.select_next(now=NOON)
        self.assertIsNotNone(noon["candidate"])
        self.assertEqual(noon["reason"], "ok")

    # -- 主题黑名单 / 静音主题 ------------------------------------------------

    def test_block_topics_effective(self):
        pe, _ = _make_engine(self.db, "user_a", FakeMemoryStore())
        pe.update_settings({"block_topics": ["basic"]})
        cands = pe.generate_candidates(now=NOON)
        self.assertFalse(any(c["topic"] == "basic" for c in cands))

        nxt = pe.select_next(now=NOON)
        self.assertIsNotNone(nxt["candidate"])
        self.assertNotEqual(nxt["candidate"]["topic"], "basic")

    def test_mute_topic_suppresses_repeat(self):
        pe, _ = _make_engine(self.db, "user_a", FakeMemoryStore())
        pe.mute_topic("role", days=30)

        cands = pe.generate_candidates(now=NOON)
        self.assertFalse(any(c["topic"] == "role" for c in cands))

        q = pe.queue(now=NOON)
        self.assertEqual(len(q["muted"]), 1)
        self.assertEqual(q["muted"][0]["topic"], "role")

    # -- answer：落记忆 + 同步画像；memory_store=None 优雅降级 ----------------

    def test_answer_saves_memory_and_updates_profile(self):
        mem = FakeMemoryStore()
        pe, um = _make_engine(self.db, "user_a", mem)
        nxt = pe.select_next(now=NOON)
        qid = nxt["candidate"]["id"]

        result = pe.answer(qid, "我叫邓博元，电子信息工程大三", auto_save=True)
        self.assertEqual(len(result["saved_memory_ids"]), 1)
        self.assertEqual(len(result["profile_updates"]), 1)

        # 记忆确实写入假记忆引擎
        self.assertEqual(len(mem.added), 1)
        self.assertEqual(mem.added[0]["source"], "proactive")

        # 画像同步：对应维度条目值为回答内容
        profile_items = um.list()["items"]
        self.assertTrue(any("邓博元" in e["value"] for e in profile_items))

        # 队列状态：已回答
        q = pe.queue(now=NOON)
        self.assertEqual(len(q["answered"]), 1)
        self.assertEqual(q["answered"][0]["answer"], "我叫邓博元，电子信息工程大三")

    def test_answer_graceful_without_memory_store(self):
        pe, um = _make_engine(self.db, "user_b", memory=None)
        nxt = pe.select_next(now=NOON)
        qid = nxt["candidate"]["id"]

        result = pe.answer(qid, "我最近在研究世界模型", auto_save=True)
        # 无记忆引擎：saved_memory_ids 为空，但画像仍同步
        self.assertEqual(result["saved_memory_ids"], [])
        self.assertEqual(len(result["profile_updates"]), 1)
        self.assertTrue(any("世界模型" in e["value"] for e in um.list()["items"]))

    # -- paused 生效 ----------------------------------------------------------

    def test_paused_blocks(self):
        pe, _ = _make_engine(self.db, "user_a", FakeMemoryStore())
        pe.update_settings({"paused": True})
        nxt = pe.select_next(now=NOON)
        self.assertIsNone(nxt["candidate"])
        self.assertEqual(nxt["reason"], "paused")

    # -- 设置持久化 -----------------------------------------------------------

    def test_settings_roundtrip(self):
        pe, _ = _make_engine(self.db, "user_a", FakeMemoryStore())
        pe.update_settings({
            "max_per_day": 5,
            "block_topics": ["privacy"],
            "auto_save": False,
        })
        s = pe.settings()
        self.assertEqual(s["max_per_day"], 5)
        self.assertEqual(s["block_topics"], ["privacy"])
        self.assertFalse(s["auto_save"])

    # -- 账号隔离 -------------------------------------------------------------

    def test_account_isolation(self):
        pe_a, um_a = _make_engine(self.db, "user_a", FakeMemoryStore())
        pe_b, um_b = _make_engine(self.db, "user_b", FakeMemoryStore())

        nxt = pe_a.select_next(now=NOON)
        pe_a.answer(nxt["candidate"]["id"], "A 的私人信息")

        # A 有一条已回答，B 的队列完全为空
        self.assertEqual(len(pe_a.queue()["answered"]), 1)
        self.assertEqual(pe_b.queue()["answered"], [])
        self.assertEqual(pe_b.queue()["pending"], [])

        # B 的画像看不到 A 写入的条目
        self.assertEqual(um_b.list()["items"], [])
        self.assertTrue(all("A 的私人信息" not in e["value"] for e in um_b.list()["items"]))

        # B 自己生成的候选不携带 A 的 qid
        b_cands = pe_b.generate_candidates(now=NOON)
        a_qid = nxt["candidate"]["id"]
        self.assertFalse(any(c["id"] == a_qid for c in b_cands))

    # -- skip 流程 ------------------------------------------------------------

    def test_skip_marks_skipped(self):
        pe, _ = _make_engine(self.db, "user_a", FakeMemoryStore())
        nxt = pe.select_next(now=NOON)
        pe.skip(nxt["candidate"]["id"])
        q = pe.queue(now=NOON)
        self.assertEqual(len(q["skipped"]), 1)
        self.assertEqual(q["answered"], [])


    # -- 候选落库闭环（generate -> queue -> answer） --------------------------

    def test_generate_candidates_persists_to_queue(self):
        pe, _ = _make_engine(self.db, "user_a", FakeMemoryStore())
        cands = pe.generate_candidates(now=NOON)
        self.assertTrue(cands)

        q = pe.queue(now=NOON)
        pending_ids = {p["qid"] for p in q["pending"]}
        # 生成的候选全部出现在 pending 队列里
        for c in cands:
            self.assertIn(c["id"], pending_ids)

        # 队列记录带真实落库字段
        first = q["pending"][0]
        for field in ("created_at", "why", "expected_update", "score", "score_parts"):
            self.assertIn(field, first)

    def test_generate_candidates_idempotent(self):
        pe, _ = _make_engine(self.db, "user_a", FakeMemoryStore())
        pe.generate_candidates(now=NOON)
        pending_first = pe.queue(now=NOON)["pending"]
        count_first = len(pending_first)
        self.assertGreater(count_first, 0)

        pe.generate_candidates(now=NOON)
        pending_second = pe.queue(now=NOON)["pending"]
        self.assertEqual(len(pending_second), count_first)

        # 同一 (topic, question) 指纹不重复插入
        fingerprints = [(p["topic"], p["question"]) for p in pending_second]
        self.assertEqual(len(fingerprints), len(set(fingerprints)))

    def test_answer_idempotent_no_duplicate_memory(self):
        mem = FakeMemoryStore()
        pe, _ = _make_engine(self.db, "user_a", mem)
        cands = pe.generate_candidates(now=NOON)
        qid = cands[0]["id"]

        first = pe.answer(qid, "第一次回答")
        self.assertFalse(first["already_answered"])
        self.assertEqual(len(first["saved_memory_ids"]), 1)
        self.assertEqual(len(mem.added), 1)

        # 重复回答同一 qid：不再写记忆、不再同步画像
        second = pe.answer(qid, "重复回答")
        self.assertTrue(second["already_answered"])
        self.assertEqual(second["saved_memory_ids"], [])
        self.assertEqual(second["profile_updates"], [])
        self.assertEqual(len(mem.added), 1)


    # -- queue 条目对外形状：id 为主键，qid 为兼容别名 ------------------------

    def test_queue_items_use_id_shape(self):
        pe, _ = _make_engine(self.db, "user_a", FakeMemoryStore())
        pe.generate_candidates(now=NOON)

        pending = pe.queue(now=NOON)["pending"]
        self.assertTrue(pending)
        first = pending[0]
        # 必备对外字段
        for field in ("id", "question", "why", "topic", "expected_update",
                      "score", "score_parts", "type", "created_at", "status"):
            self.assertIn(field, first)
        self.assertEqual(first["id"], first["qid"])
        self.assertEqual(first["status"], "pending")

        # 用条目 id 回答能成功闭环
        res = pe.answer(first["id"], "队列条目闭环回答")
        self.assertFalse(res["already_answered"])

        answered = pe.queue(now=NOON)["answered"]
        self.assertTrue(answered)
        ans = answered[0]
        self.assertIn("id", ans)
        self.assertEqual(ans["id"], ans["qid"])
        self.assertEqual(ans["status"], "answered")

    def test_muted_entries_keep_topic_shape(self):
        pe, _ = _make_engine(self.db, "user_a", FakeMemoryStore())
        pe.mute_topic("role", days=30)
        muted = pe.queue()["muted"]
        self.assertEqual(len(muted), 1)
        self.assertEqual(muted[0]["topic"], "role")
        self.assertIn("until_at", muted[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)

