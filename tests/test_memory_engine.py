"""记忆引擎测试（契约 1.4，共 7 条）。

运行（项目根目录）::

    C:\\...\\Python310\\python.exe -m unittest tests.test_memory_engine -v
"""

import os
import random
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from siu_memory import MemoryStore  # noqa: E402

TYPES = ["semantic", "episodic", "preference", "goal", "task", "reflection", "interaction"]

CN_FILLER = [
    "用户在复习信号与系统的调制解调章节",
    "周末和朋友打了两小时羽毛球",
    "早餐习惯喝豆浆配包子",
    "课程表周三下午有实验课",
    "提醒自己周四前提交课程作业",
    "今天日记里记录了情绪波动",
    "和同学讨论了项目分工安排",
    "整理了上周的日常开销记录",
    "提醒事项：记得去驿站取快递",
    "复盘了本周的学习节奏与状态",
]

EN_FILLER = [
    "The weekly review meeting was moved to Friday afternoon.",
    "Project documentation needs to be updated before release.",
    "User prefers concise answers with concrete examples.",
    "The assignment deadline has been extended by three days.",
    "Lab report notes were saved in the shared folder.",
]


class MemoryEngineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="siu_mem_test_")
        self.db = os.path.join(self.tmp, "mem.db")
        self.store = MemoryStore(self.db, "user-A")

    def tearDown(self):
        self.store.close()

    # 1. 1000 条合成记忆检索命中 + 耗时 ------------------------------------- #
    def test_1000_synthetic_search_hit_and_timing(self):
        rng = random.Random(20261203)
        # 三条目标记忆
        t1 = self.store.add(
            "semantic",
            "具身智能中的世界模型用于预测动作后的环境状态变化",
            importance=0.95, entities=["具身智能", "世界模型"],
        )
        t2 = self.store.add(
            "semantic",
            "研究世界模型在具身智能导航任务中的应用与仿真评估",
            importance=0.5,
        )
        t3 = self.store.add(
            "semantic",
            "结合世界模型提升具身智能在长时序决策中的表现",
            importance=0.5,
        )

        # 997 条填充记忆（七类混合、中英混合）
        for i in range(997):
            mtype = TYPES[i % len(TYPES)]
            if i % 2 == 0:
                content = rng.choice(CN_FILLER) + "（编号 %d）" % i
            else:
                content = rng.choice(EN_FILLER) + " (#%d)" % i
            self.store.add(mtype, content, importance=rng.random() * 0.5,
                           dedupe=False)

        stats = self.store.stats()
        self.assertEqual(stats["total"], 1000)

        start = time.perf_counter()
        result = self.store.search("具身智能 世界模型", limit=50, token_budget=1200)
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        ids = [item["memory_id"] for item in result["items"]]
        for target in (t1["memory_id"], t2["memory_id"], t3["memory_id"]):
            self.assertIn(target, ids, "目标记忆必须被检索命中")
        self.assertEqual(ids[0], t1["memory_id"], "top1 必须是最相关的 T1")
        self.assertLessEqual(result["tokens_used"], 1200)
        # 只用 ASCII 输出：Windows CI 控制台默认 cp1252，中文 print 会抛 UnicodeEncodeError
        print("\n[1000-memory search] total=%d tokens=%d elapsed=%.2f ms"
              % (result["total"], result["tokens_used"], elapsed_ms))

    # 2. 时间/类型过滤 + token_budget 截断 ---------------------------------- #
    def test_filters_and_token_budget(self):
        old = self.store.add("semantic", "去年记录的一条早期学习笔记",
                             structured={"when": "old"})
        new = self.store.add("preference", "最近形成的一条沟通偏好",
                             structured={"when": "new"})
        self.store.add("task", "待办：整理实验数据表格")

        # 类型过滤
        by_type = self.store.search("笔记 偏好 待办", types=["preference"], limit=20)
        self.assertTrue(all(i["memory_type"] == "preference" for i in by_type["items"]))
        self.assertIn(new["memory_id"], [i["memory_id"] for i in by_type["items"]])

        # 时间过滤：把 old 回拨到 2020 年
        self.store._conn.execute(
            "UPDATE memories SET created_at = ? WHERE memory_id = ?",
            ("2020-01-01T00:00:00+00:00", old["memory_id"]),
        )
        self.store._conn.commit()
        since = "2026-01-01T00:00:00+00:00"
        recent = self.store.search("笔记 偏好 待办", since=since, limit=20)
        recent_ids = [i["memory_id"] for i in recent["items"]]
        self.assertNotIn(old["memory_id"], recent_ids)
        self.assertIn(new["memory_id"], recent_ids)

        # token_budget 截断：每条约 60 个中文字符 ≈ 60 tokens，预算 150
        long_pool = ["信号与系统复习要点" * 6] * 5
        for idx, content in enumerate(long_pool):
            self.store.add("reflection", content + " %d" % idx, dedupe=False)
        budget = self.store.search("信号与系统", token_budget=150, limit=20)
        self.assertLessEqual(budget["tokens_used"], 150)
        self.assertTrue(budget["truncated"])

    # 3. 重复 add 不产生第二行 --------------------------------------------- #
    def test_dedupe_no_duplicate_row(self):
        first = self.store.add("preference", "用户偏好使用 VS Code 编写 Python 脚本")
        second = self.store.add("preference", "用户偏好使用 VS Code 编写 Python 脚本")
        self.assertEqual(first["memory_id"], second["memory_id"])
        self.assertEqual(self.store.stats()["total"], 1)

    # 4. 旧偏好被新偏好 supersede ------------------------------------------ #
    def test_supersede_chain(self):
        old = self.store.add("preference", "我更喜欢早起学习")
        new = self.store.add("preference", "我现在习惯晚上学习")
        self.assertTrue(self.store.supersede(old["memory_id"], new["memory_id"]))

        old_row = self.store.get(old["memory_id"])
        new_row = self.store.get(new["memory_id"])
        self.assertEqual(old_row["status"], "superseded")
        self.assertEqual(new_row["supersedes"], old["memory_id"])

        default_res = self.store.search("学习 习惯", limit=20)
        default_ids = [i["memory_id"] for i in default_res["items"]]
        self.assertNotIn(old["memory_id"], default_ids)

        incl_res = self.store.search("学习 习惯", include_superseded=True, limit=20)
        incl_ids = [i["memory_id"] for i in incl_res["items"]]
        self.assertIn(old["memory_id"], incl_ids)
        self.assertIn(new["memory_id"], incl_ids)

    # 5. 软删 → 恢复 → 可检索；硬删后不可见但 history 仍在 ---------------- #
    def test_soft_delete_restore_hard_delete(self):
        m = self.store.add("episodic", "一次可被删除的临时记忆")
        mid = m["memory_id"]

        self.assertTrue(self.store.delete(mid))
        self.assertIsNone(self.store.get(mid))
        self.assertNotIn(mid, [i["memory_id"] for i in self.store.list()["items"]])

        self.assertTrue(self.store.restore(mid))
        self.assertEqual(self.store.get(mid)["status"], "active")
        res = self.store.search("临时记忆", limit=20)
        self.assertIn(mid, [i["memory_id"] for i in res["items"]])

        self.assertTrue(self.store.delete(mid, hard=True))
        self.assertIsNone(self.store.get(mid))
        history = self.store.get_history(mid)
        self.assertTrue(history, "硬删后 history 快照必须保留")

    # 6. 账号隔离：两个 user_id 同库互不可见 ------------------------------- #
    def test_account_isolation(self):
        self.store.add("semantic", "A 用户的私有记忆：只属于用户 A")
        self.store.add("preference", "A 用户的偏好记录")
        other = MemoryStore(self.db, "user-B")
        try:
            other.add("semantic", "B 用户的私有记忆：只属于用户 B")
            other.add("task", "B 用户的待办事项")

            a_list = self.store.list()
            b_list = other.list()
            self.assertEqual(a_list["total"], 2)
            self.assertEqual(b_list["total"], 2)
            a_ids = {i["memory_id"] for i in a_list["items"]}
            b_ids = {i["memory_id"] for i in b_list["items"]}
            self.assertFalse(a_ids & b_ids)

            a_search = self.store.search("私有记忆 待办", limit=20)
            b_search = other.search("私有记忆 待办", limit=20)
            self.assertFalse({i["memory_id"] for i in a_search["items"]}
                             & {i["memory_id"] for i in b_search["items"]})

            self.assertEqual(self.store.stats()["total"], 2)
            self.assertEqual(other.stats()["total"], 2)
        finally:
            other.close()

    # 7. 衰减只降权：陈旧行仍在结果里，但排序靠后 -------------------------- #
    def test_decay_only_downrank(self):
        fresh = self.store.add("semantic", "最近关注的世界模型调研笔记")
        stale = self.store.add("semantic", "很早以前记下的世界模型相关条目")
        # 回拨 stale 的时间与访问计数
        self.store._conn.execute(
            "UPDATE memories SET created_at = ?, last_accessed_at = ?, access_count = 0"
            " WHERE memory_id = ?",
            ("2020-01-01T00:00:00+00:00", "2020-01-01T00:00:00+00:00",
             stale["memory_id"]),
        )
        self.store._conn.commit()

        res = self.store.search("世界模型", limit=20)
        ids = [i["memory_id"] for i in res["items"]]
        self.assertIn(stale["memory_id"], ids, "陈旧行不能被删除，仍应出现在结果里")
        self.assertIn(fresh["memory_id"], ids)
        self.assertLess(ids.index(fresh["memory_id"]), ids.index(stale["memory_id"]),
                        "新鲜行必须排在陈旧行之前")

    # 8. 带空格 CJK 记录：无空格查询「实验报告」必须召回 --------------------- #
    def test_spaced_cjk_recalled_by_unspaced_query(self):
        spaced = self.store.add(
            "reflection", "普通记录 课程 实验 报告 作业 复习", dedupe=False
        )
        res = self.store.search("实验报告", limit=20)
        ids = [i["memory_id"] for i in res["items"]]
        self.assertIn(spaced["memory_id"], ids,
                      "「实验报告」必须命中带空格的「实验 报告」记录")

    # 9. 纯英文查询正常召回 ------------------------------------------------- #
    def test_english_query_recall(self):
        en = self.store.add(
            "semantic",
            "The world model predicts next states in robot navigation tasks",
            dedupe=False,
        )
        res = self.store.search("world model", limit=20)
        ids = [i["memory_id"] for i in res["items"]]
        self.assertIn(en["memory_id"], ids, "英文查询 world model 必须命中英文记录")

    # 10. 覆盖率排序：全匹配条目排在部分匹配之前 ---------------------------- #
    def test_coverage_ranking_full_before_partial(self):
        full = self.store.add("semantic", "具身智能 世界模型 调研笔记",
                              importance=0.5)
        partial = self.store.add("semantic", "世界模型 综述阅读",
                                 importance=0.5)
        res = self.store.search("具身智能 世界模型", limit=20)
        ids = [i["memory_id"] for i in res["items"]]
        self.assertIn(full["memory_id"], ids)
        self.assertIn(partial["memory_id"], ids)
        self.assertLess(ids.index(full["memory_id"]), ids.index(partial["memory_id"]),
                        "全匹配条目覆盖率更高，必须排在部分匹配之前")

    # 11. 短词「具身智能」仍命中且 top1 不变 ------------------------------- #
    def test_short_cjk_query_top1_unchanged(self):
        t1 = self.store.add(
            "semantic",
            "具身智能中的世界模型用于预测动作后的环境状态变化",
            importance=0.95,
        )
        self.store.add("semantic", "研究世界模型在具身智能导航任务中的应用",
                       importance=0.5)
        res = self.store.search("具身智能", limit=20)
        ids = [i["memory_id"] for i in res["items"]]
        self.assertIn(t1["memory_id"], ids)
        self.assertEqual(ids[0], t1["memory_id"], "短词查询 top1 仍应为最相关条目")


if __name__ == "__main__":
    unittest.main(verbosity=2)
