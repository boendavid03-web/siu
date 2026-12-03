"""记忆迁移测试（契约 1.4，共 4 条）。

运行（项目根目录）::

    C:\\...\\Python310\\python.exe -m unittest tests.test_memory_migration -v
"""

import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from siu_memory import MemoryStore  # noqa: E402
from siu_memory.migration import migrate_state_memories, main  # noqa: E402


def _make_state():
    return {
        "memories": [
            {"id": "s1", "text": "偏好早睡早起", "section": "偏好",
             "ts": "2026-03-01T08:00:00+00:00"},
            {"id": "s2", "text": "关注具身智能方向", "section": "方向",
             "ts": "2026-03-02T09:00:00+00:00"},
            {"id": "s3", "text": "喜欢用表格整理进度", "section": "方式",
             "ts": "2026-03-03T10:00:00+00:00"},
            {"id": "s4", "text": "近期状态有些焦虑", "section": "状态",
             "ts": "2026-03-04T11:00:00+00:00"},
            {"id": "s5", "text": "", "section": "偏好",
             "ts": "2026-03-05T12:00:00+00:00"},
        ]
    }


class MemoryMigrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="siu_mig_test_")
        self.db = os.path.join(self.tmp, "mem.db")
        self.store = MemoryStore(self.db, "user-mig")

    def tearDown(self):
        self.store.close()

    # 1. 5 条构造数据（含 1 条空文本非法）：added=4 invalid=1 ---------------- #
    def test_first_migration_counts(self):
        result = migrate_state_memories(self.store, _make_state())
        self.assertEqual(result["found"], 5)
        self.assertEqual(result["added"], 4)
        self.assertEqual(result["skipped"], 0)
        self.assertEqual(result["invalid"], 1)
        self.assertFalse(result["dry_run"])

        by_ext = {m["external_id"]: m for m in self.store.list(limit=100)["items"]}
        self.assertEqual(by_ext["s1"]["memory_type"], "preference")
        self.assertEqual(by_ext["s2"]["memory_type"], "semantic")
        self.assertEqual(by_ext["s3"]["memory_type"], "preference")
        self.assertEqual(by_ext["s4"]["memory_type"], "episodic")

    # 2. 重复迁移幂等：added=0 skipped=4 ----------------------------------- #
    def test_idempotent_rerun(self):
        migrate_state_memories(self.store, _make_state())
        again = migrate_state_memories(self.store, _make_state())
        self.assertEqual(again["added"], 0)
        self.assertEqual(again["skipped"], 4)
        self.assertEqual(again["invalid"], 1)
        self.assertEqual(self.store.stats()["total"], 4)

    # 3. 原内容逐字一致、ts 保留到 created_at ------------------------------ #
    def test_content_verbatim_and_ts_preserved(self):
        migrate_state_memories(self.store, _make_state())
        items = {m["external_id"]: m for m in self.store.list(limit=100)["items"]}

        expect = {item["id"]: item for item in _make_state()["memories"]}
        for ext, mem in items.items():
            self.assertEqual(mem["content"], expect[ext]["text"])
            self.assertEqual(mem["created_at"], expect[ext]["ts"])
            self.assertEqual(mem["source"], "legacy:siu_state")

    # 4. 迁移失败回滚：抛错且不留半截数据；不可写路径直接抛错 -------------- #
    def test_failure_rollback_and_unwritable_path(self):
        state = _make_state()

        calls = {"n": 0}
        original = self.store.insert_legacy

        def flaky_insert(*args, **kwargs):
            calls["n"] += 1
            row = original(*args, **kwargs)
            if calls["n"] == 2:
                raise RuntimeError("simulated write failure")
            return row

        self.store.insert_legacy = flaky_insert
        with self.assertRaises(RuntimeError):
            migrate_state_memories(self.store, state)

        # 事务回滚后第一条也不得留下
        self.assertEqual(self.store.stats()["total"], 0)
        self.assertEqual(self.store.list(limit=100)["items"], [])

        # 不可写/非法路径：把已存在的目录当作 db 文件打开必须抛错
        with self.assertRaises((OSError, sqlite3.OperationalError)):
            MemoryStore(self.tmp, "user-bad")

    # 附带：CLI __main__ 入口 dry-run 与实跑 -------------------------------- #
    def test_cli_entrypoint(self):
        state_path = os.path.join(self.tmp, "state.json")
        with open(state_path, "w", encoding="utf-8") as fh:
            json.dump(_make_state(), fh, ensure_ascii=False)
        cli_db = os.path.join(self.tmp, "cli.db")

        rc = main(["--state", state_path, "--db", cli_db,
                   "--user-id", "u-cli", "--dry-run"])
        self.assertEqual(rc, 0)
        # dry-run 不得写入任何记忆行（允许连接初始化空库）。
        dry_check = MemoryStore(cli_db, "u-cli")
        try:
            self.assertEqual(dry_check.stats()["total"], 0)
        finally:
            dry_check.close()

        rc = main(["--state", state_path, "--db", cli_db, "--user-id", "u-cli"])
        self.assertEqual(rc, 0)
        check = MemoryStore(cli_db, "u-cli")
        try:
            self.assertEqual(check.stats()["total"], 4)
        finally:
            check.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
