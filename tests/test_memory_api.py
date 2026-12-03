# -*- coding: utf-8 -*-
"""Phase 1 记忆接口的端到端验收（真实起服务 + 真实 HTTP + 真实 SQLite）。

覆盖：
1. 新增/列表/搜索/统计
2. 修改后历史留档（旧值可追溯）
3. 软删除→恢复
4. 旧偏好被新偏好替代（supersedes）
5. 导出→导入（幂等）
6. JSON 旧记忆迁移：跑两次不重复
7. 账号隔离：B 搜不到 A 的记忆
8. 未登录无法访问记忆接口
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import siu_test_support as S  # noqa: E402


class MemoryApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.appdir = S.make_appdir()
        cls.port = S.free_port()
        cls.mod = S.load_module(cls.appdir, cls.port)
        cls.mod.notify_windows = lambda *a, **k: None
        cls.server = S.LiveServer(cls.mod, cls.port).__enter__()
        cls.u1, cls.t1 = cls.server.register("记忆甲", "T-1")
        cls.u2, cls.t2 = cls.server.register("记忆乙", "T-2")

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)

    def add(self, content, mtype="semantic", token=None, **kw):
        body = {"content": content, "memory_type": mtype}
        body.update(kw)
        code, j = self.server.request("/memory/add", method="POST", token=token or self.t1, body=body)
        self.assertEqual(code, 200, j)
        return j["memory"]

    def test_auth_required(self):
        code, _ = self.server.request("/memory/list")
        self.assertEqual(code, 401)

    def test_add_search_update_delete_restore(self):
        m1 = self.add("用户在做具身智能与世界模型方向的研究", "goal", importance=0.9)
        m2 = self.add("用户偏好简洁直接的回答风格，不喜欢客套", "preference")
        self.assertTrue(m1["memory_id"].startswith("m_"))

        code, j = self.server.request("/memory/search?q=" + "具身智能", token=self.t1)
        self.assertEqual(code, 200, j)
        self.assertGreaterEqual(j["total"], 1)
        self.assertIn("具身智能", j["items"][0]["content"])
        self.assertLessEqual(j["tokens_used"], 1200)

        code, j = self.server.request("/memory/list?type=preference", token=self.t1)
        self.assertGreaterEqual(j["total"], 1)
        self.assertTrue(all(it["memory_type"] == "preference" for it in j["items"]))

        code, j = self.server.request("/memory/update", method="POST", token=self.t1,
                                      body={"memory_id": m2["memory_id"], "content": "用户偏好极简、直接的回答"})
        self.assertEqual(code, 200, j)
        code, j = self.server.request("/memory/history?memory_id=" + m2["memory_id"], token=self.t1)
        self.assertTrue(any("不喜欢客套" in str(h) for h in j["items"]), j)

        code, j = self.server.request("/memory/delete", method="POST", token=self.t1,
                                      body={"memory_id": m2["memory_id"]})
        self.assertTrue(j["ok"])
        code, j = self.server.request("/memory/list?limit=200", token=self.t1)
        self.assertNotIn(m2["memory_id"], [it["memory_id"] for it in j["items"]])

        code, j = self.server.request("/memory/restore", method="POST", token=self.t1,
                                      body={"memory_id": m2["memory_id"]})
        self.assertTrue(j["ok"])
        code, j = self.server.request("/memory/list?limit=200", token=self.t1)
        self.assertIn(m2["memory_id"], [it["memory_id"] for it in j["items"]])

        code, j = self.server.request("/memory/stats", token=self.t1)
        self.assertGreaterEqual(j["total"], 2)
        self.assertIn("goal", j["by_type"])

    def test_preference_superseded(self):
        old = self.add("用户喜欢每天早起六点跑步", "preference", importance=0.8)
        code, j = self.server.request("/memory/add", method="POST", token=self.t1,
                                      body={"content": "用户改成了晚上九点游泳，不再晨跑",
                                            "memory_type": "preference",
                                            "supersedes": old["memory_id"], "importance": 0.8})
        self.assertEqual(code, 200, j)
        new = j["memory"]
        code, j = self.server.request("/memory/list?limit=300", token=self.t1)
        active_ids = [it["memory_id"] for it in j["items"]]
        self.assertIn(new["memory_id"], active_ids)
        self.assertNotIn(old["memory_id"], active_ids, "旧偏好应被替代，不再出现在默认列表")

        code, j = self.server.request("/memory/list?limit=300&status=superseded", token=self.t1)
        self.assertIn(old["memory_id"], [it["memory_id"] for it in j["items"]])

    def test_export_import_idempotent(self):
        self.add("导出测试记忆 Alpha", "reflection")
        code, j = self.server.request("/memory/export", token=self.t1)
        self.assertEqual(code, 200)
        data = j["data"]
        self.assertGreater(len(data["memories"]), 0)

        code, j = self.server.request("/memory/import", method="POST", token=self.t1,
                                      body={"data": data, "dry_run": True})
        self.assertEqual(code, 200, j)
        self.assertEqual(j["added"], 0, "重复导入不应新增")

        # 导入到另一个账号：数据属于 B，A 看不到 B 的
        before = self.server.request("/memory/list?limit=300", token=self.t2)[1]["total"]
        code, j = self.server.request("/memory/import", method="POST", token=self.t2, body={"data": data})
        self.assertEqual(code, 200, j)
        self.assertGreaterEqual(j["added"], 1)
        after = self.server.request("/memory/list?limit=300", token=self.t2)[1]["total"]
        self.assertGreater(after, before)

    def test_migrate_from_legacy_state_twice(self):
        state = {"memories": [
            {"id": "old1", "text": "喜欢用 Python 写仿真脚本", "section": "偏好", "ts": 1700000000000},
            {"id": "old2", "text": "在准备 28Fall 博士申请", "section": "方向", "ts": 1700000100000},
            {"id": "old3", "text": "最近在焦虑经济问题", "section": "状态", "ts": 1700000200000},
            {"id": "old4", "text": "   ", "section": "偏好", "ts": 1700000300000},
        ]}
        self.mod._user_state_path(self.u1["id"]).write_text(json.dumps(state, ensure_ascii=False),
                                                            encoding="utf-8")
        code, j = self.server.request("/memory/migrate", method="POST", token=self.t1, body={"dry_run": True})
        self.assertEqual(code, 200, j)
        self.assertEqual(j["found"], 4)
        self.assertEqual(j["added"], 3)
        self.assertEqual(j["invalid"], 1)
        code, j2 = self.server.request("/memory/list?limit=300&status=active", token=self.t1)
        self.assertEqual(j2["total"], 3, "dry-run 不应写库，正式迁移后应有 3 条")

        code, j = self.server.request("/memory/migrate", method="POST", token=self.t1, body={})
        self.assertEqual(j["added"], 3)
        code, j = self.server.request("/memory/migrate", method="POST", token=self.t1, body={})
        self.assertEqual(j["added"], 0, "重复迁移不应重复写入")
        self.assertEqual(j["skipped"], 3)

        code, j = self.server.request("/memory/search?q=博士申请", token=self.t1)
        self.assertGreaterEqual(j["total"], 1)

    def test_user_isolation(self):
        self.add("甲的私密记忆：银行卡密码提示是宠物名", "semantic", sensitivity="sensitive")
        code, j = self.server.request("/memory/search?q=" + "银行卡", token=self.t2)
        self.assertEqual(j["total"], 0, "乙不应搜到甲的记忆")


if __name__ == "__main__":
    unittest.main(verbosity=2)
