# -*- coding: utf-8 -*-
"""演示数据模式（tools/demo_data.py）单元测试。

运行（项目根目录）::

    python -m unittest tests.test_demo_mode -v

覆盖：
1. seed 后 Studio / 画像 / 记忆 / 课表 / 待办 fixture 存在且内容自洽；
2. clear 后演示文件被删，非演示文件原样保留；
3. 指向真实用户数据目录（user_states / user_memory / studio_data）的 appdir
   必须抛错，且目录内容 / mtime 不变；
4. 重复 seed 幂等；
5. ``--status`` CLI 输出不含真实目录名 / 绝对路径；
6. CLI seed / clear 往返退出码为 0。
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.demo_data import (  # noqa: E402
    DEMO_FILES,
    REAL_DATA_DIR_NAMES,
    clear,
    seed,
    status,
    DemoModePathError,
)

# 与 siu_user_model.DIMENSIONS 对齐的本地副本，避免测试耦合内部实现细节。
_PROFILE_DIMENSIONS = {
    "basic", "role", "interest_long", "interest_short", "project",
    "goal_long", "goal_short", "skill", "habit", "interaction_pref",
    "idea", "experience",
}


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class TestDemoModeSeed(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="siu_demo_test_"))

    # -- 1. seed 后 fixture 存在且自洽 ----------------------------------------

    def test_seed_creates_self_consistent_fixtures(self):
        written = seed(self.tmp)
        self.assertEqual(len(written), len(DEMO_FILES))

        # 全部演示文件落盘
        for rel in DEMO_FILES:
            self.assertTrue((self.tmp / rel).exists(), f"缺少演示文件：{rel}")

        # 记忆条目：字段齐全，类型合法
        memories = _read_json(self.tmp / "memories.json")
        self.assertGreaterEqual(len(memories), 3)
        for entry in memories:
            for field in ("memory_id", "type", "content", "status",
                          "source", "created_at"):
                self.assertIn(field, entry)
            self.assertTrue(entry["content"].strip())

        # 画像快照：维度合法；confirmed ⊆ dimensions；条目字段齐全
        snapshot = _read_json(self.tmp / "profile_snapshot.json")
        self.assertEqual(snapshot["user_id"], "demo-user")
        dimensions = snapshot["dimensions"]
        confirmed = snapshot["confirmed_dimensions"]
        self.assertTrue(dimensions)
        for dim, entries in dimensions.items():
            self.assertIn(dim, _PROFILE_DIMENSIONS)
            for entry in entries:
                for field in ("entry_id", "dimension", "key", "value",
                              "source", "confidence", "confirmed", "status"):
                    self.assertIn(field, entry)
        # 已确认视图不能多出维度 / 条目
        for dim, entries in confirmed.items():
            self.assertIn(dim, dimensions)
            confirmed_ids = {e["entry_id"] for e in entries}
            dimension_ids = {e["entry_id"] for e in dimensions[dim]}
            self.assertTrue(confirmed_ids <= dimension_ids)

        # Studio 模块 + 2 条记录，module_id 互相对应
        module = _read_json(self.tmp / "studio/modules/paper-manager/module.json")
        records = _read_json(self.tmp / "studio/modules/paper-manager/records.json")
        self.assertEqual(module["module_id"], "paper-manager")
        self.assertEqual(records["module_id"], module["module_id"])
        self.assertEqual(len(records["records"]), 2)
        for record in records["records"]:
            for field in ("record_id", "title", "venue", "status"):
                self.assertIn(field, record)

        # 课表 / 待办结构自洽
        schedule = _read_json(self.tmp / "schedule.json")
        self.assertTrue(schedule["week"])
        for day in schedule["week"]:
            self.assertTrue(day["slots"])
        todos = _read_json(self.tmp / "todos.json")
        self.assertGreaterEqual(len(todos["items"]), 1)
        for todo in todos["items"]:
            self.assertIn("todo_id", todo)
            self.assertIn("text", todo)

    # -- 4. 重复 seed 幂等 ---------------------------------------------------

    def test_seed_is_idempotent(self):
        first = seed(self.tmp)
        first_snapshot = {
            rel: (self.tmp / rel).read_text(encoding="utf-8") for rel in DEMO_FILES
        }
        second = seed(self.tmp)
        self.assertEqual(len(second), len(first))
        for rel in DEMO_FILES:
            self.assertEqual(
                (self.tmp / rel).read_text(encoding="utf-8"),
                first_snapshot[rel],
                f"重复 seed 后内容变化：{rel}",
            )
        # Studio 记录不会被重复追加
        records = _read_json(self.tmp / "studio/modules/paper-manager/records.json")
        self.assertEqual(len(records["records"]), 2)

    # -- 2. clear 只删演示文件，保留非演示文件 --------------------------------

    def test_clear_leaves_only_non_demo_files(self):
        seed(self.tmp)
        sentinel = self.tmp / "keep_my_own_state.txt"
        sentinel.write_text("非演示文件，必须保留", encoding="utf-8")

        removed = clear(self.tmp)
        self.assertEqual(len(removed), len(DEMO_FILES))

        # 演示文件全部消失
        for rel in DEMO_FILES:
            self.assertFalse((self.tmp / rel).exists(), f"未清理演示文件：{rel}")
        # 非演示文件原样保留
        self.assertTrue(sentinel.exists())
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "非演示文件，必须保留")
        # 演示自建目录被清空回收
        self.assertFalse((self.tmp / "studio").exists())


class TestDemoModeGuard(unittest.TestCase):
    # -- 3. 拒绝真实目录，且目录不被改动 -------------------------------------

    def test_rejects_real_directories_and_leaves_them_untouched(self):
        root = Path(tempfile.mkdtemp(prefix="siu_demo_guard_"))
        # 三个真实目录名做成常量比对；在临时目录下模拟同名子目录。
        self.assertEqual(set(REAL_DATA_DIR_NAMES),
                         {"user_states", "user_memory", "studio_data"})

        before = {}
        for name in REAL_DATA_DIR_NAMES:
            fake_dir = root / name
            fake_dir.mkdir(parents=True, exist_ok=True)
            sentinel = fake_dir / "sentinel.txt"
            sentinel.write_text("original", encoding="utf-8")
            before[name] = {"content": sentinel.read_text(encoding="utf-8"),
                            "mtime": sentinel.stat().st_mtime_ns}

        for action in (seed, clear, status):
            for name in REAL_DATA_DIR_NAMES:
                with self.assertRaises(DemoModePathError):
                    action(root / name)
                # 嵌套在真实目录名下的路径同样拒绝
                with self.assertRaises(DemoModePathError):
                    action(root / name / "nested")

        # 三个被模拟的真实目录：内容与 mtime 不变，且没有混入演示文件
        for name in REAL_DATA_DIR_NAMES:
            sentinel = root / name / "sentinel.txt"
            self.assertTrue(sentinel.exists())
            self.assertEqual(sentinel.read_text(encoding="utf-8"), before[name]["content"])
            self.assertEqual(sentinel.stat().st_mtime_ns, before[name]["mtime"])
            leftovers = [p for p in (root / name).rglob("*") if p.is_file()
                         and p.name != "sentinel.txt"]
            self.assertEqual(leftovers, [], f"{name} 下出现演示产物：{leftovers}")

    def test_rejects_empty_appdir(self):
        with self.assertRaises(DemoModePathError):
            seed(None)
        with self.assertRaises(DemoModePathError):
            seed("   ")


class TestDemoModeCli(unittest.TestCase):
    """命令行入口的端到端 smoke。"""

    def _run(self, *argv):
        return subprocess.run(
            [sys.executable, str(ROOT / "tools" / "demo_data.py"), *argv],
            capture_output=True, text=True, cwd=str(ROOT), timeout=30,
        )

    # -- 5. --status 输出不含真实路径 ----------------------------------------

    def test_status_output_has_no_real_paths(self):
        appdir = Path(tempfile.mkdtemp(prefix="siu_demo_cli_"))
        seed(appdir)

        proc = self._run("--status", "--appdir", str(appdir))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("seeded=true", proc.stdout)
        for real_name in REAL_DATA_DIR_NAMES:
            self.assertNotIn(real_name, proc.stdout)
            self.assertNotIn(real_name, proc.stderr)
        # 状态输出也不应回显本机绝对路径（只允许相对文件名）
        self.assertNotIn("C:\\", proc.stdout)
        self.assertNotIn("/Users/", proc.stdout)

    # -- 6. CLI seed / clear 往返 --------------------------------------------

    def test_cli_seed_clear_roundtrip(self):
        appdir = Path(tempfile.mkdtemp(prefix="siu_demo_cli_"))

        seeded = self._run("--seed", "--appdir", str(appdir))
        self.assertEqual(seeded.returncode, 0, seeded.stderr)
        self.assertIn("seeded 6", seeded.stdout)

        cleared = self._run("--clear", "--appdir", str(appdir))
        self.assertEqual(cleared.returncode, 0, cleared.stderr)
        self.assertIn("cleared 6", cleared.stdout)
        self.assertFalse((appdir / "memories.json").exists())

    def test_cli_rejects_real_dir_exit_code(self):
        appdir = Path(tempfile.mkdtemp(prefix="siu_demo_cli_guard_"))
        blocked = appdir / "user_states"
        proc = self._run("--seed", "--appdir", str(blocked))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("ERROR", proc.stderr)
        self.assertFalse(blocked.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
