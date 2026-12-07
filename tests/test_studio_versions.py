# -*- coding: utf-8 -*-
"""versions.py · VersionArchive 直测：快照 / 列表 / current / 回滚 / 不存在 / 跨账号。

全部使用 tempfile 临时 db，不触碰仓库真实数据。
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from siu_studio.versions import VersionArchive  # noqa: E402

_DDL = """
CREATE TABLE IF NOT EXISTS studio_modules (
    user_id TEXT NOT NULL, module_id TEXT NOT NULL,
    manifest_json TEXT NOT NULL, current_version TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL, PRIMARY KEY(user_id, module_id)
);
CREATE TABLE IF NOT EXISTS studio_versions (
    user_id TEXT NOT NULL, module_id TEXT NOT NULL,
    version TEXT NOT NULL, manifest_json TEXT NOT NULL,
    created_at TEXT NOT NULL, PRIMARY KEY(user_id, module_id, version)
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _manifest(version: str, note: str = "") -> dict:
    return {"id": "demo", "name": "演示", "version": version,
            "schema": {"entity": "item", "fields": [
                {"key": "title", "type": "text", "max_len": 50}]},
            "note": note}


class TestVersionArchive(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="siu_versions_test_")
        self.db_path = os.path.join(self.tmp, "versions_test.db")

        def connect() -> sqlite3.Connection:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_DDL)
            return conn

        self.connect = connect
        self.archive = VersionArchive(connect)
        self.uid = "u_a"
        self.mid = "demo"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _seed_module(self, version: str, manifest: dict, active: int = 1) -> None:
        now = _now()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO studio_modules "
                "(user_id, module_id, manifest_json, current_version, "
                " active, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (self.uid, self.mid,
                 json.dumps(manifest, ensure_ascii=False), version,
                 active, now, now))

    def test_snapshot_and_list_versions(self):
        self.archive.snapshot(self.uid, self.mid, "0.1.0", _manifest("0.1.0", "A"))
        self.archive.snapshot(self.uid, self.mid, "0.2.0", _manifest("0.2.0", "B"))
        self._seed_module("0.2.0", _manifest("0.2.0", "B"))

        versions = self.archive.list_versions(self.uid, self.mid)
        self.assertEqual([v["version"] for v in versions], ["0.1.0", "0.2.0"])
        self.assertTrue(all(v["active"] for v in versions))
        by_version = {v["version"]: v for v in versions}
        self.assertFalse(by_version["0.1.0"]["is_current"])
        self.assertTrue(by_version["0.2.0"]["is_current"])
        self.assertEqual(self.archive.current(self.uid, self.mid), "0.2.0")

    def test_snapshot_overwrite_same_version_keeps_one_row(self):
        self.archive.snapshot(self.uid, self.mid, "0.1.0", _manifest("0.1.0", "A"))
        self.archive.snapshot(self.uid, self.mid, "0.1.0", _manifest("0.1.0", "A2"))
        self._seed_module("0.1.0", _manifest("0.1.0", "A2"))
        versions = self.archive.list_versions(self.uid, self.mid)
        self.assertEqual(len(versions), 1)

    def test_rollback_restores_pointer_and_keeps_history(self):
        manifest_a = _manifest("0.1.0", "A")
        manifest_b = _manifest("0.2.0", "B")
        self.archive.snapshot(self.uid, self.mid, "0.1.0", manifest_a)
        self.archive.snapshot(self.uid, self.mid, "0.2.0", manifest_b)
        self._seed_module("0.2.0", manifest_b)

        restored = self.archive.rollback(self.uid, self.mid, "0.1.0")
        self.assertEqual(restored, "0.1.0")
        self.assertEqual(self.archive.current(self.uid, self.mid), "0.1.0")

        # 版本行一条不少
        versions = self.archive.list_versions(self.uid, self.mid)
        self.assertEqual({v["version"] for v in versions}, {"0.1.0", "0.2.0"})
        self.assertTrue(versions[0]["is_current"])

        # 模块指针上的 manifest 已恢复成 A
        with self.connect() as conn:
            row = conn.execute(
                "SELECT manifest_json FROM studio_modules "
                "WHERE user_id = ? AND module_id = ?",
                (self.uid, self.mid)).fetchone()
        self.assertEqual(json.loads(row["manifest_json"])["note"], "A")

    def test_rollback_missing_version_returns_none(self):
        self.archive.snapshot(self.uid, self.mid, "0.1.0", _manifest("0.1.0"))
        self._seed_module("0.1.0", _manifest("0.1.0"))
        self.assertIsNone(self.archive.rollback(self.uid, self.mid, "9.9.9"))
        self.assertEqual(self.archive.current(self.uid, self.mid), "0.1.0")

    def test_cross_user_invisible(self):
        self.archive.snapshot(self.uid, self.mid, "0.1.0", _manifest("0.1.0"))
        self._seed_module("0.1.0", _manifest("0.1.0"))

        other = "u_b"
        self.assertEqual(self.archive.list_versions(other, self.mid), [])
        self.assertIsNone(self.archive.current(other, self.mid))
        self.assertIsNone(self.archive.rollback(other, self.mid, "0.1.0"))

    def test_missing_module_returns_empty_and_none(self):
        self.assertEqual(self.archive.list_versions(self.uid, "no-such"), [])
        self.assertIsNone(self.archive.current(self.uid, "no-such"))
        self.assertIsNone(self.archive.rollback(self.uid, "no-such", "0.1.0"))


if __name__ == "__main__":
    unittest.main()
