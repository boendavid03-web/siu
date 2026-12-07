# -*- coding: utf-8 -*-
"""2.1.1 来源权限（provenance）回归：P01–P17。

原则：派生信息（画像/时间线）必须所有来源都可用；任一被禁用、删除、替代、
类型不允许、敏感不允许、无法解析或查询失败 → 整条不发送。
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from siu_memory import MemoryStore  # noqa: E402
from siu_user_model import UserModelStore  # noqa: E402
from siu_context import build_context  # noqa: E402
from siu_context.provenance import (  # noqa: E402
    ProvenancePolicy,
    R_DELETED,
    R_DISABLED,
    R_ERROR,
    R_MISSING,
    R_PRIVACY,
    R_TYPE,
)


class SensitivityPolicy:
    """按允许的敏感级别判定，模拟 remote/local 差异。"""

    def __init__(self, allowed):
        self.allowed = set(allowed)

    def allows(self, item, *, local=False):
        return str(item.get("sensitivity") or "normal") in self.allowed


def payload(**kw):
    base = {"messages": [{"role": "user", "content": "申请季要怎么安排"}],
            "use_memory": True}
    base.update(kw)
    return base


class ProvenanceTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="siu_prov_")
        self.db = os.path.join(self.dir, "memory.db")
        self.store = MemoryStore(self.db, "u_test")
        self.um = UserModelStore(self.db, "u_test")

    def tearDown(self):
        try:
            self.store.close()
        except Exception:  # noqa: BLE001
            pass

    # -- helpers -------------------------------------------------------
    def _mem(self, mtype, text, **kw):
        return self.store.add(mtype, text, **kw)

    def _entry(self, dim, key, value, ids, source="memory"):
        e = self.um.upsert(dim, key, value, source=source, memory_ids=list(ids))
        self.assertIsNotNone(e)
        return e

    def _build(self, *, prov=None, **kw):
        body = payload(**{k: v for k, v in kw.items()
                          if k in ("memory_types", "use_memory")})
        if kw.get("query"):
            body["memory_query"] = kw["query"]
        return build_context(body, store=self.store, profile=self.um,
                             local_model=True, provenance=prov)

    def _assert_absent(self, res, text):
        self.assertNotIn(text, res.system_extra)

    # -- P01 -----------------------------------------------------------
    def test_p01_single_source_type(self):
        g = self._mem("goal", "今年完成十次塘朗山徒步")
        p = self._mem("preference", "我习惯先看底层原理再看结论")
        self._entry("interaction_pref", "底层原理", "我习惯先看底层原理再看结论",
                    [p["memory_id"]])
        res = self._build(memory_types=["goal"], query="塘朗山 徒步 十次",
                          prov=ProvenancePolicy(self.store, allowed_types={"goal"},
                                                local_model=True))
        self.assertIn("十次塘朗山", res.system_extra)
        self._assert_absent(res, "底层原理")
        self.assertTrue(any(d["reason"] == R_TYPE
                            for d in res.context_used["dropped_items"]))

    # -- P02 -----------------------------------------------------------
    def test_p02_multi_source_type_any_blocked_blocks_all(self):
        g = self._mem("goal", "目标：申请 28Fall 具身智能 PhD")
        p = self._mem("preference", "偏好：先讲底层原理")
        self._entry("goal_long", "28Fall", "融合：申请 28Fall，偏好先讲底层原理",
                    [g["memory_id"], p["memory_id"]])
        res = self._build(memory_types=["goal"],
                          prov=ProvenancePolicy(self.store, allowed_types={"goal"},
                                                local_model=True))
        self._assert_absent(res, "先讲底层原理")
        self._assert_absent(res, "融合：")
        self.assertTrue(any(d["reason"] == R_TYPE
                            for d in res.context_used["dropped_items"]))

    # -- P03 -----------------------------------------------------------
    def test_p03_multi_source_usage_disabled_blocks_all(self):
        a = self._mem("goal", "目标 A：申请季时间线")
        b = self._mem("goal", "目标 B：需要隐藏的私人计划")
        self.store.set_usage(b["memory_id"], False)
        self._entry("goal_long", "申请季", "申请季时间线（结合隐藏计划）",
                    [a["memory_id"], b["memory_id"]])
        res = self._build(memory_types=["goal"])
        self._assert_absent(res, "结合隐藏计划")
        self.assertTrue(any(d["reason"] == R_DISABLED
                            for d in res.context_used["dropped_items"]))

    # -- P04 -----------------------------------------------------------
    def test_p04_multi_source_sensitive_blocks_all(self):
        n = self._mem("goal", "目标：每周跑三次")
        s = self._mem("goal", "目标：治疗某种私人疾病", sensitivity="sensitive")
        self._entry("goal_long", "健康", "每周跑三次，并在治疗私人疾病",
                    [n["memory_id"], s["memory_id"]])
        res = self._build(memory_types=["goal"],
                          prov=ProvenancePolicy(self.store, allowed_types={"goal"},
                                                privacy=SensitivityPolicy({"normal"}),
                                                local_model=False))
        self._assert_absent(res, "私人疾病")
        self.assertTrue(any(d["reason"] == R_PRIVACY
                            for d in res.context_used["dropped_items"]))

    # -- P05 / P06 -----------------------------------------------------
    def test_p05_p06_timeline_independent_of_profile_top6(self):
        bad = self._mem("preference", "我住在某个不愿公开的地址")
        entries = []
        for i in range(7):
            e = self.um.upsert("interaction_pref", "k%d" % i, "偏好条目 %d" % i,
                               source="user")
            entries.append(e)
        bad_entry = self.um.upsert("interaction_pref", "secret", "我住在某个不愿公开的地址",
                                   source="memory", memory_ids=[bad["memory_id"]])
        # 让受限条目排在同一维度最后（前 6 条之外），并确保在 7 天时间线里。
        # 用「相对现在」的时间戳，避免测试随日历漂移（曾经写死 2026-12-0x）。
        from datetime import datetime, timedelta
        now = datetime.now()
        conn = self.store._conn
        with self.store._lock:
            conn.execute("UPDATE profile_entries SET updated_at = ? WHERE entry_id = ?",
                         ((now - timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%S"),
                          bad_entry["entry_id"]))
            for i, e in enumerate(entries):
                conn.execute("UPDATE profile_entries SET updated_at = ? WHERE entry_id = ?",
                             ((now - timedelta(days=2, minutes=i)).strftime("%Y-%m-%dT%H:%M:%S"),
                              e["entry_id"]))
            conn.commit()
        self.store.set_usage(bad["memory_id"], False)
        res = self._build(memory_types=["preference"])
        self._assert_absent(res, "不愿公开的地址")
        # 时间线独立记录该丢弃，不依赖画像是否进入上下文。
        self.assertTrue(any(d["kind"] == "timeline" and d["reason"] == R_DISABLED
                            for d in res.context_used["dropped_items"]))

    # -- P07 -----------------------------------------------------------
    def test_p07_more_than_1000_memories(self):
        for i in range(1005):
            self.store.add("semantic", "批量记忆 %d" % i, source="import")
        self.assertIsNotNone(self.store.get("m_bulk_unused") or True)
        rows = self.store.list(status="active", limit=2000)["items"]
        self.assertGreater(len(rows), 1000)
        last = [r for r in rows if r["content"] == "批量记忆 1004"][0]
        self.store.set_usage(last["memory_id"], False)
        self._entry("interest_long", "bulk", "批量记忆 1004（受限）",
                    [last["memory_id"]])
        res = self._build(memory_types=["interest"])
        self._assert_absent(res, "批量记忆 1004")
        self.assertTrue(any(d["reason"] == R_DISABLED
                            for d in res.context_used["dropped_items"]))

    # -- P08 -----------------------------------------------------------
    def test_p08_source_deleted(self):
        m = self._mem("preference", "已被删除的偏好内容")
        self._entry("interaction_pref", "del", "已被删除的偏好内容", [m["memory_id"]])
        self.store.delete(m["memory_id"])
        res = self._build(memory_types=["preference"])
        self._assert_absent(res, "已被删除的偏好内容")
        self.assertTrue(any(d["reason"] == R_DELETED
                            for d in res.context_used["dropped_items"]))

    # -- P09 -----------------------------------------------------------
    def test_p09_source_superseded(self):
        old = self._mem("preference", "旧偏好：住址在 A 小区")
        new = self._mem("preference", "新偏好：住址在 B 小区", supersedes=old["memory_id"])
        self.assertTrue(self.store.supersede(old["memory_id"], new["memory_id"]))
        self._entry("interaction_pref", "addr", "住址在 A 小区", [old["memory_id"]])
        res = self._build(memory_types=["preference"])
        self._assert_absent(res, "住址在 A 小区")
        self.assertTrue(any(d["reason"] == R_DELETED
                            for d in res.context_used["dropped_items"]))
        self.assertIsNotNone(new)

    # -- P10 -----------------------------------------------------------
    def test_p10_unresolvable_source_id(self):
        self._entry("goal_long", "ghost", "来源不存在的画像内容", ["m_does_not_exist"])
        res = self._build(memory_types=["goal"])
        self._assert_absent(res, "来源不存在的画像内容")
        self.assertTrue(any(d["reason"] == R_MISSING
                            for d in res.context_used["dropped_items"]))

    # -- P11 -----------------------------------------------------------
    def test_p11_permission_query_failure_fails_closed(self):
        m = self._mem("preference", "查询失败时也不能泄露的偏好")
        self._entry("interaction_pref", "err", "查询失败时也不能泄露的偏好",
                    [m["memory_id"]])
        self.store.get_many = lambda ids: (_ for _ in ()).throw(RuntimeError("db down"))
        res = self._build(memory_types=["preference"])
        self._assert_absent(res, "查询失败时也不能泄露的偏好")
        self.assertTrue(any(d["reason"] == R_ERROR
                            for d in res.context_used["dropped_items"]))

    # -- P12 -----------------------------------------------------------
    def test_p12_sensitive_summary_paraphrase_blocked_by_source(self):
        s = self._mem("goal", "原句：我在某医院治疗焦虑与失眠", sensitivity="sensitive")
        self._entry("goal_long", "健康摘要", "近期有持续就医安排", [s["memory_id"]])
        res = self._build(memory_types=["goal"],
                          prov=ProvenancePolicy(self.store, allowed_types={"goal"},
                                                privacy=SensitivityPolicy({"normal"}),
                                                local_model=False))
        self._assert_absent(res, "持续就医安排")
        self.assertTrue(any(d["reason"] == R_PRIVACY
                            for d in res.context_used["dropped_items"]))

    # -- P13 / P14 -----------------------------------------------------
    def test_p13_use_memory_false_closes_profile_and_timeline(self):
        m = self._mem("goal", "目标：申请 28Fall")
        self._entry("goal_long", "28Fall", "申请 28Fall 的长目标", [m["memory_id"]])
        res = self._build(use_memory=False)
        self.assertEqual(res.system_extra.strip(), "")
        types = {i["type"] for i in res.context_used["items"]}
        self.assertFalse(types & {"memory", "profile", "timeline", "task"})

    def test_p14_empty_memory_types_closes_everything(self):
        m = self._mem("goal", "目标：申请 28Fall")
        self._entry("goal_long", "28Fall", "申请 28Fall 的长目标", [m["memory_id"]])
        res = self._build(memory_types=[])
        self.assertEqual(res.system_extra.strip(), "")
        self.assertEqual(res.context_used["items"], [])

    # -- P15 -----------------------------------------------------------
    def test_p15_context_used_matches_final_system(self):
        m = self._mem("goal", "目标：每周读两篇论文")
        self._entry("goal_long", "paper", "每周读两篇论文", [m["memory_id"]])
        res = self._build(memory_types=["goal"])
        self.assertTrue(res.context_used["items"])
        flat = " ".join(res.system_extra.split())
        for item in res.context_used["items"]:
            label = " ".join(str(item["label"]).split())
            self.assertIn(label, flat)
        for d in res.context_used["dropped_items"]:
            if d.get("reason") == R_DISABLED:
                self.assertNotIn(d.get("id"), res.system_extra)

    # -- P16 -----------------------------------------------------------
    def test_p16_local_allows_remote_blocks(self):
        s = self._mem("goal", "目标：处理家庭医疗账单", sensitivity="sensitive")
        self._entry("goal_long", "bill", "处理家庭医疗账单", [s["memory_id"]])
        local = self._build(memory_types=["goal"],
                            prov=ProvenancePolicy(self.store, allowed_types={"goal"},
                                                  privacy=SensitivityPolicy(
                                                      {"normal", "sensitive"}),
                                                  local_model=True))
        self.assertIn("家庭医疗账单", local.system_extra)
        remote = self._build(memory_types=["goal"],
                             prov=ProvenancePolicy(self.store, allowed_types={"goal"},
                                                   privacy=SensitivityPolicy({"normal"}),
                                                   local_model=False))
        self._assert_absent(remote, "家庭医疗账单")

    # -- P17 -----------------------------------------------------------
    def test_p17_account_isolation(self):
        other = MemoryStore(self.db, "u_other")
        m1 = self._mem("goal", "用户一的私密目标", sensitivity="sensitive")
        m2 = other.add("goal", "用户二的私密目标", sensitivity="sensitive")
        self.store.set_usage(m1["memory_id"], False)
        v1 = ProvenancePolicy(self.store, allowed_types={"goal"},
                              privacy=SensitivityPolicy({"normal"}), local_model=False)
        v2 = ProvenancePolicy(other, allowed_types={"goal"},
                              privacy=SensitivityPolicy({"normal"}), local_model=False)
        self.assertFalse(v1.check({"source": "memory", "memory_ids": [m1["memory_id"]]}).allowed)
        self.assertFalse(v2.check({"source": "memory", "memory_ids": [m2["memory_id"]]}).allowed)
        # 对方记忆在本人库里根本查不到，必须 missing（不是允许）。
        cross = v1.check({"source": "memory", "memory_ids": [m2["memory_id"]]})
        self.assertFalse(cross.allowed)
        self.assertEqual(cross.reason, R_MISSING)
        # 用户一禁用不影响用户二自身权限位
        self.assertTrue(other.get(m2["memory_id"])["usage_enabled"])
        other.close()


if __name__ == "__main__":
    unittest.main()
