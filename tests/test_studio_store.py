# -*- coding: utf-8 -*-
"""StudioStore 存储层单测：全部使用 tempfile 临时 db，绝不触碰仓库真实数据。"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from siu_studio import ManifestError, StudioStore  # noqa: E402


def _manifest(version: str = "0.1.0", mid: str = "paper-manager",
              description: str = "") -> dict:
    return {
        "id": mid,
        "name": "科研论文管理",
        "version": version,
        "kind": "list",
        "description": description,
        "schema": {
            "entity": "paper",
            "label": "论文",
            "fields": [
                {"key": "title", "label": "标题", "type": "text",
                 "required": True, "max_len": 200},
                {"key": "status", "label": "状态", "type": "enum",
                 "required": False, "options": ["撰写中", "已投稿"]},
            ],
        },
    }


class TestStudioStore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="siu_studio_test_")
        self.db_path = os.path.join(self.tmp, "studio_test.db")
        self.store = StudioStore(self.db_path)
        self.uid_a = "u_a"
        self.uid_b = "u_b"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------------------------------------------------------- 模块 CRUD

    def test_create_list_get(self):
        module = self.store.create_module(self.uid_a, _manifest())
        self.assertEqual(module["id"], "paper-manager")
        self.assertEqual(module["version"], "0.1.0")
        self.assertTrue(module["active"])
        self.assertEqual(module["record_count"], 0)
        self.assertIn("schema", module["manifest"])

        summaries = self.store.list_modules(self.uid_a)
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]["id"], "paper-manager")

        fetched = self.store.get_module(self.uid_a, "paper-manager")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["manifest"]["id"], "paper-manager")

    def test_duplicate_id_raises_module_exists(self):
        self.store.create_module(self.uid_a, _manifest())
        with self.assertRaises(ValueError) as ctx:
            self.store.create_module(self.uid_a, _manifest())
        self.assertEqual(str(ctx.exception), "module_exists")

    def test_update_produces_new_version_snapshot(self):
        self.store.create_module(self.uid_a, _manifest("0.1.0"))
        updated = self.store.update_module(
            self.uid_a, "paper-manager", _manifest("0.2.0"))
        self.assertIsNotNone(updated)
        self.assertEqual(updated["version"], "0.2.0")

        versions = self.store.list_versions(self.uid_a, "paper-manager")
        self.assertEqual([v["version"] for v in versions], ["0.1.0", "0.2.0"])
        current = [v for v in versions if v["is_current"]]
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]["version"], "0.2.0")
        self.assertTrue(all(v["active"] for v in versions))

    def test_update_version_unchanged_rejected(self):
        self.store.create_module(self.uid_a, _manifest("0.1.0"))
        with self.assertRaises(ValueError):
            self.store.update_module(
                self.uid_a, "paper-manager", _manifest("0.1.0"))

    # ---------------------------------------------------------- 回滚非破坏

    def test_rollback_non_destructive(self):
        self.store.create_module(self.uid_a, _manifest("0.1.0"))
        r1 = self.store.create_record(
            self.uid_a, "paper-manager", {"title": "第一版记录"})
        self.store.update_module(
            self.uid_a, "paper-manager", _manifest("0.2.0"))
        r2 = self.store.create_record(
            self.uid_a, "paper-manager", {"title": "第二版记录"})

        # 回滚到 0.1.0
        rolled = self.store.rollback(self.uid_a, "paper-manager", "0.1.0")
        self.assertIsNotNone(rolled)
        self.assertEqual(rolled["version"], "0.1.0")

        # 版本行一条不少，current 指向 0.1.0
        versions = self.store.list_versions(self.uid_a, "paper-manager")
        self.assertEqual({v["version"] for v in versions},
                         {"0.1.0", "0.2.0"})
        current = [v for v in versions if v["is_current"]]
        self.assertEqual(current[0]["version"], "0.1.0")

        # 旧版本下写入的记录依然全部可读
        records = self.store.list_records(self.uid_a, "paper-manager")
        self.assertEqual(records["total"], 2)
        titles = {item["data"]["title"] for item in records["items"]}
        self.assertEqual(titles, {"第一版记录", "第二版记录"})
        self.assertIsNotNone(self.store.get_record(
            self.uid_a, "paper-manager", r1["rid"]))
        self.assertIsNotNone(self.store.get_record(
            self.uid_a, "paper-manager", r2["rid"]))

        # 还能再切回 0.2.0
        again = self.store.rollback(self.uid_a, "paper-manager", "0.2.0")
        self.assertEqual(again["version"], "0.2.0")
        versions = self.store.list_versions(self.uid_a, "paper-manager")
        self.assertEqual(len(versions), 2)

    def test_rollback_then_upgrade_picks_free_version_and_keeps_old(self):
        # 回滚 V1 → 再改功能：请求号撞到历史 V2 时必须避让到新号，
        # 旧 V2 快照原样保留、可读回，不得被新内容覆盖。
        self.store.create_module(
            self.uid_a, _manifest("0.1.0", description="V1"))
        v2 = self.store.update_module(
            self.uid_a, "paper-manager",
            _manifest("0.1.1", description="V2"))
        self.assertEqual(v2["version"], "0.1.1")

        rolled = self.store.rollback(self.uid_a, "paper-manager", "0.1.0")
        self.assertEqual(rolled["version"], "0.1.0")

        again = self.store.update_module(
            self.uid_a, "paper-manager",
            _manifest("0.1.1", description="V2-prime"))
        self.assertIsNotNone(again)
        self.assertNotEqual(again["version"], "0.1.1")
        self.assertEqual(again["version"], "0.1.2")

        # 旧 V2 原始 manifest 仍能读回，未被 V2-prime 覆盖
        stored_v2 = self._raw_version_manifest(
            self.uid_a, "paper-manager", "0.1.1")
        self.assertEqual(stored_v2["description"], "V2")
        versions = {v["version"] for v in
                    self.store.list_versions(self.uid_a, "paper-manager")}
        self.assertEqual(versions, {"0.1.0", "0.1.1", "0.1.2"})

    # ---------------------------------------------------------- 记录 CRUD

    def test_record_crud_pagination_and_search(self):
        self.store.create_module(self.uid_a, _manifest())
        rids = []
        for i in range(25):
            rec = self.store.create_record(
                self.uid_a, "paper-manager", {"title": f"alpha-{i:02d}"})
            rids.append(rec["rid"])

        page1 = self.store.list_records(
            self.uid_a, "paper-manager", limit=10, offset=0)
        self.assertEqual(page1["total"], 25)
        self.assertEqual(len(page1["items"]), 10)

        page2 = self.store.list_records(
            self.uid_a, "paper-manager", limit=10, offset=10)
        self.assertEqual(len(page2["items"]), 10)
        page3 = self.store.list_records(
            self.uid_a, "paper-manager", limit=10, offset=20)
        self.assertEqual(len(page3["items"]), 5)

        found = self.store.list_records(
            self.uid_a, "paper-manager", q="alpha-07")
        self.assertEqual(found["total"], 1)
        self.assertEqual(found["items"][0]["data"]["title"], "alpha-07")

        # 读 / 改 / 删
        one = self.store.get_record(self.uid_a, "paper-manager", rids[0])
        self.assertEqual(one["data"]["title"], "alpha-00")
        updated = self.store.update_record(
            self.uid_a, "paper-manager", rids[0], {"status": "已投稿"})
        self.assertEqual(updated["data"]["status"], "已投稿")
        self.assertEqual(updated["data"]["title"], "alpha-00")

        self.assertTrue(self.store.delete_record(
            self.uid_a, "paper-manager", rids[1]))
        self.assertIsNone(self.store.get_record(
            self.uid_a, "paper-manager", rids[1]))

    def test_create_record_invalid_raises_manifest_error(self):
        self.store.create_module(self.uid_a, _manifest())
        with self.assertRaises(ManifestError) as ctx:
            self.store.create_record(self.uid_a, "paper-manager", {})
        self.assertIn("title", ctx.exception.fields)
        self.assertTrue(ctx.exception.errors)

    # ---------------------------------------------------------- 遗留字段 vs 外部输入

    def test_rollback_update_preserves_legacy_unknown_field(self):
        """回滚到旧版本后 update_record：当前 Schema 不认识的历史遗留字段必须保留。"""
        self.store.create_module(self.uid_a, _manifest("0.1.0"))
        rec = self.store.create_record(
            self.uid_a, "paper-manager", {"title": "首轮论文"})

        # 升级 V2：新增 github_url 字段并写入链接
        v2 = _manifest("0.2.0")
        v2["schema"]["fields"].append(
            {"key": "github_url", "label": "GitHub 链接", "type": "text",
             "required": False, "max_len": 200})
        self.store.update_module(self.uid_a, "paper-manager", v2)
        self.store.update_record(
            self.uid_a, "paper-manager", rec["rid"],
            {"github_url": "https://github.com/example/siu-paper"})

        # 回滚 V1：当前 Schema 已不认识 github_url
        self.store.rollback(self.uid_a, "paper-manager", "0.1.0")

        # V1 视角下只改标题；修复前 V2 遗留字段会被整条覆盖写回时静默丢弃
        self.store.update_record(
            self.uid_a, "paper-manager", rec["rid"], {"title": "首轮论文-改标题"})

        row = self.store.get_record(
            self.uid_a, "paper-manager", rec["rid"])
        self.assertEqual(row["data"]["title"], "首轮论文-改标题")
        self.assertEqual(row["data"]["github_url"],
                         "https://github.com/example/siu-paper")

        # 直读 SQLite 原始 data_json，证明字段确实落库（不是读缓存）
        conn = sqlite3.connect(self.db_path)
        try:
            raw = conn.execute(
                "SELECT data_json FROM studio_records "
                "WHERE user_id = ? AND module_id = ? AND rid = ?",
                (self.uid_a, "paper-manager", rec["rid"])).fetchone()[0]
        finally:
            conn.close()
        self.assertIn("github_url", raw)
        self.assertIn("https://github.com/example/siu-paper", raw)

    def test_external_unknown_field_not_persisted(self):
        """客户端本次请求体带来的未知字段属于外部输入，必须拒绝/丢弃，不得落库。"""
        self.store.create_module(self.uid_a, _manifest())

        # create 路径：注入的未知键不得写入
        rec = self.store.create_record(
            self.uid_a, "paper-manager",
            {"title": "外部注入尝试", "evil_field": "injected",
             "github_url": "should-not-land"})
        data = self.store.get_record(
            self.uid_a, "paper-manager", rec["rid"])["data"]
        self.assertEqual(data["title"], "外部注入尝试")
        self.assertNotIn("evil_field", data)
        self.assertNotIn("github_url", data)

        # update 路径：同样不得把请求体里的未知键写进库，遗留旧值也不被其覆盖
        self.store.update_record(
            self.uid_a, "paper-manager", rec["rid"],
            {"status": "已投稿", "evil_field": "injected-2"})
        data2 = self.store.get_record(
            self.uid_a, "paper-manager", rec["rid"])["data"]
        self.assertEqual(data2["status"], "已投稿")
        self.assertNotIn("evil_field", data2)
        self.assertNotIn("github_url", data2)

    # ---------------------------------------------------------- 删除模块

    def _raw_count(self, table: str, uid: str, mid: str) -> int:
        conn = sqlite3.connect(self.db_path)
        try:
            return conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE user_id = ? AND module_id = ?",
                (uid, mid)).fetchone()[0]
        finally:
            conn.close()

    def _raw_version_manifest(self, uid: str, mid: str, version: str) -> dict | None:
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT manifest_json FROM studio_versions "
                "WHERE user_id = ? AND module_id = ? AND version = ?",
                (uid, mid, version)).fetchone()
            return json.loads(row[0]) if row else None
        finally:
            conn.close()

    def test_delete_keep_data_when_not_purge(self):
        self.store.create_module(self.uid_a, _manifest())
        self.store.create_record(
            self.uid_a, "paper-manager", {"title": "保留条目"})
        self.assertTrue(self.store.delete_module(
            self.uid_a, "paper-manager", purge_data=False))
        self.assertEqual(self.store.list_modules(self.uid_a), [])
        self.assertIsNone(self.store.get_module(self.uid_a, "paper-manager"))
        # 记录与版本快照保留
        self.assertEqual(self._raw_count(
            "studio_records", self.uid_a, "paper-manager"), 1)
        self.assertEqual(self._raw_count(
            "studio_versions", self.uid_a, "paper-manager"), 1)

    def test_delete_purge_clears_data(self):
        self.store.create_module(self.uid_a, _manifest())
        self.store.create_record(
            self.uid_a, "paper-manager", {"title": "待清空条目"})
        self.assertTrue(self.store.delete_module(
            self.uid_a, "paper-manager", purge_data=True))
        self.assertEqual(self._raw_count(
            "studio_records", self.uid_a, "paper-manager"), 0)
        self.assertEqual(self._raw_count(
            "studio_versions", self.uid_a, "paper-manager"), 0)

    # ---------------------------------------------------------- 跨用户隔离

    def test_cross_user_isolation(self):
        self.store.create_module(self.uid_a, _manifest())
        rec = self.store.create_record(
            self.uid_a, "paper-manager", {"title": "A 的私有记录"})

        # B 读不到 A 的模块
        self.assertIsNone(
            self.store.get_module(self.uid_b, "paper-manager"))
        self.assertEqual(self.store.list_modules(self.uid_b), [])

        # B 读不到 A 的记录（模块不存在返回 None，不泄露存在性）
        self.assertIsNone(self.store.list_records(self.uid_b, "paper-manager"))
        self.assertIsNone(self.store.get_record(
            self.uid_b, "paper-manager", rec["rid"]))

        # B 不能改 / 删 A 的记录，不能动 A 的模块
        self.assertIsNone(self.store.update_record(
            self.uid_b, "paper-manager", rec["rid"], {"status": "已投稿"}))
        self.assertFalse(self.store.delete_record(
            self.uid_b, "paper-manager", rec["rid"]))
        self.assertIsNone(self.store.set_active(
            self.uid_b, "paper-manager", False))
        self.assertFalse(self.store.delete_module(
            self.uid_b, "paper-manager"))
        self.assertEqual(
            self.store.list_versions(self.uid_b, "paper-manager"), [])

        # A 自己的数据完好
        own = self.store.list_records(self.uid_a, "paper-manager")
        self.assertEqual(own["total"], 1)

    def test_cross_user_version_snapshots_isolated(self):
        # 跨账号同 module_id / 同 version id：各自快照互不覆盖、互不读取。
        self.store.create_module(
            self.uid_a, _manifest("0.1.0", description="A-V1"))
        self.store.update_module(
            self.uid_a, "paper-manager",
            _manifest("0.1.1", description="A-V2"))

        self.store.create_module(
            self.uid_b, _manifest("0.1.0", description="B-V1"))
        v2_b = self.store.update_module(
            self.uid_b, "paper-manager",
            _manifest("0.1.1", description="B-V2"))
        self.assertEqual(v2_b["version"], "0.1.1")

        a_v2 = self._raw_version_manifest(
            self.uid_a, "paper-manager", "0.1.1")
        b_v2 = self._raw_version_manifest(
            self.uid_b, "paper-manager", "0.1.1")
        self.assertEqual(a_v2["description"], "A-V2")
        self.assertEqual(b_v2["description"], "B-V2")
        self.assertEqual(
            {v["version"] for v in
             self.store.list_versions(self.uid_a, "paper-manager")},
            {"0.1.0", "0.1.1"})
        self.assertEqual(
            {v["version"] for v in
             self.store.list_versions(self.uid_b, "paper-manager")},
            {"0.1.0", "0.1.1"})


if __name__ == "__main__":
    unittest.main()
