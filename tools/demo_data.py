# -*- coding: utf-8 -*-
"""SIU 演示数据模式（alpha 产品化线）。

用途
====
在调用方显式传入的临时目录里，生成一套自洽的假数据，供前端 / Studio / 画像
接口在没有真实用户数据时联调、演示。产物全部落在传入的 ``appdir`` 之下，
**绝不写入仓库根下的真实用户数据目录**（``user_states/``、``user_memory/``、
``studio_data/``）。

为什么要做路径保护
==================
真实目录里是用户个人状态、认知层 SQLite 与 Studio 记录，一旦演示模式误写进去，
会污染真实数据且无法自动分辨哪份是演示产物。因此本模块：

1. ``appdir`` 必须显式传入，空 / 缺失直接报错；
2. 路径 ``resolve()`` 后逐段比对，只要路径片段命中 ``REAL_DATA_DIR_NAMES``
   中的任一真实目录名，即抛 :class:`DemoModePathError` 并退出；
3. ``clear()`` 只按 :data:`DEMO_FILES` 清单删除本模块自己造的文件，不做
   通配删除，也不会动 ``appdir`` 里既有的其他文件。

命令行
======
    python tools/demo_data.py --seed   --appdir ./tmp/demo_app
    python tools/demo_data.py --clear  --appdir ./tmp/demo_app
    python tools/demo_data.py --status --appdir ./tmp/demo_app

Python 接口
===========
    from tools.demo_data import seed, clear, status

    written = seed(appdir)   # -> list[Path]，写入的演示文件
    removed = clear(appdir)  # -> list[Path]，删除的演示文件
    report  = status(appdir) # -> dict，各演示文件是否存在 + seeded 汇总
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Sequence

# ---------------------------------------------------------------------------
# 常量：真实目录保护清单 + 演示模式自有文件清单
# ---------------------------------------------------------------------------

#: 仓库根下的真实用户数据目录名。演示模式解析后的 appdir 路径片段命中任一即拒绝。
REAL_DATA_DIR_NAMES: Sequence[str] = ("user_states", "user_memory", "studio_data")

#: 演示模式在 ``appdir`` 内拥有的全部相对路径。
#: ``seed`` 写这些文件；``clear`` 只按这份清单删，不做通配删除。
DEMO_FILES: Sequence[str] = (
    "memories.json",
    "profile_snapshot.json",
    "studio/modules/paper-manager/module.json",
    "studio/modules/paper-manager/records.json",
    "schedule.json",
    "todos.json",
)

#: ``seed`` 时创建、``clear`` 后若为空则逐层删除的目录（自底向上删）。
DEMO_DIRS: Sequence[str] = (
    "studio/modules/paper-manager",
    "studio/modules",
    "studio",
)

DEMO_USER_ID = "demo-user"
DEMO_TIMESTAMP = "2026-12-01T09:00:00+08:00"


class DemoModeError(Exception):
    """演示数据模式基础异常。"""


class DemoModePathError(DemoModeError, ValueError):
    """``appdir`` 非法：为空，或解析后命中受保护的真实用户数据目录。"""


# ---------------------------------------------------------------------------
# 路径校验
# ---------------------------------------------------------------------------


def _resolve_appdir(appdir: str | Path | None) -> Path:
    """校验并解析 appdir；命中真实目录名时抛 :class:`DemoModePathError`。"""
    if appdir is None or str(appdir).strip() == "":
        raise DemoModePathError("appdir 必须显式传入，不允许为空或 None。")

    path = Path(appdir).expanduser().resolve()
    lowered_parts = {part.lower() for part in path.parts}
    for real_name in REAL_DATA_DIR_NAMES:
        if real_name.lower() in lowered_parts:
            raise DemoModePathError(
                f"拒绝写入真实用户数据目录 '{real_name}'（解析后路径：{path}）。"
                "演示模式只能使用调用方传入的临时 appdir。"
            )
    return path


# ---------------------------------------------------------------------------
# 演示数据内容（自洽：记忆 / 画像 / Studio / 课表 / 待办互相对应）
# ---------------------------------------------------------------------------


def _memories_payload() -> List[dict]:
    return [
        {
            "memory_id": "demo-mem-001",
            "type": "goal",
            "content": "正在准备 28 Fall 的 CS / 具身智能方向全奖 PhD 申请。",
            "structured_data": {"topic": "phd-application", "target": "US"},
            "related_entities": ["PhD", "embodied-AI", "application"],
            "source": "demo",
            "status": "active",
            "created_at": DEMO_TIMESTAMP,
        },
        {
            "memory_id": "demo-mem-002",
            "type": "semantic",
            "content": "长期关注世界模型、VLA 与机器人导航方向的论文。",
            "structured_data": {"topic": "research-interest"},
            "related_entities": ["world-model", "VLA", "robot-navigation"],
            "source": "demo",
            "status": "active",
            "created_at": DEMO_TIMESTAMP,
        },
        {
            "memory_id": "demo-mem-003",
            "type": "preference",
            "content": "喜欢先看方法动机与实验结论，再决定是否细读公式。",
            "structured_data": {"topic": "reading-style"},
            "related_entities": ["paper-reading"],
            "source": "demo",
            "status": "active",
            "created_at": DEMO_TIMESTAMP,
        },
        {
            "memory_id": "demo-mem-004",
            "type": "task",
            "content": "本周整理导师套磁回信草稿与实习岗位清单。",
            "structured_data": {"topic": "weekly-todo"},
            "related_entities": ["outreach", "internship"],
            "source": "demo",
            "status": "active",
            "created_at": DEMO_TIMESTAMP,
        },
    ]


def _profile_snapshot_payload() -> dict:
    def entry(entry_id: str, dimension: str, key: str, value: str,
              source: str, confidence: float, confirmed: bool) -> dict:
        return {
            "entry_id": entry_id,
            "dimension": dimension,
            "key": key,
            "value": value,
            "source": source,
            "confidence": confidence,
            "confirmed": confirmed,
            "status": "active",
            "created_at": DEMO_TIMESTAMP,
            "updated_at": DEMO_TIMESTAMP,
        }

    dimensions = {
        "basic": [entry("demo-p-001", "basic", "name", "演示用户", "user", 0.9, True)],
        "role": [entry("demo-p-002", "role", "affiliation", "本科三年级 · 电子信息工程", "user", 0.8, True)],
        "interest_short": [
            entry("demo-p-003", "interest_short", "topic", "世界模型与具身智能", "inferred", 0.6, False),
        ],
        "project": [entry("demo-p-004", "project", "name", "SIU 本地记忆与画像原型", "inferred", 0.7, False)],
        "skill": [entry("demo-p-005", "skill", "lang", "Python / HTML / MATLAB", "user", 0.75, True)],
    }
    confirmed_dimensions = {
        dim: [e for e in entries if e["confirmed"]]
        for dim, entries in dimensions.items()
    }
    return {
        "user_id": DEMO_USER_ID,
        "dimensions": dimensions,
        "confirmed_dimensions": confirmed_dimensions,
        "updated_at": DEMO_TIMESTAMP,
        "demo": True,
    }


def _studio_module_payload() -> dict:
    return {
        "module_id": "paper-manager",
        "title": "论文管理",
        "kind": "collection",
        "description": "演示模块：跟踪在读论文与阅读状态（paper-manager 风格）。",
        "schema": {
            "fields": [
                {"key": "title", "label": "论文标题", "type": "text"},
                {"key": "venue", "label": "会议 / 期刊", "type": "text"},
                {"key": "status", "label": "状态", "type": "enum",
                 "options": ["reading", "done", "wishlist"]},
                {"key": "notes", "label": "备注", "type": "text"},
            ]
        },
        "demo": True,
        "created_at": DEMO_TIMESTAMP,
    }


def _studio_records_payload() -> dict:
    return {
        "module_id": "paper-manager",
        "records": [
            {
                "record_id": "demo-rec-001",
                "title": "World Models for Embodied Agents",
                "venue": "CoRL 2026",
                "status": "reading",
                "notes": "演示记录 1：重点看规划与长程记忆部分。",
                "updated_at": DEMO_TIMESTAMP,
            },
            {
                "record_id": "demo-rec-002",
                "title": "A Survey on Vision-Language-Action Models",
                "venue": "arXiv",
                "status": "wishlist",
                "notes": "演示记录 2：列入下周阅读清单。",
                "updated_at": DEMO_TIMESTAMP,
            },
        ],
        "demo": True,
    }


def _schedule_payload() -> dict:
    return {
        "user_id": DEMO_USER_ID,
        "demo": True,
        "week": [
            {"day": "Mon", "slots": [
                {"time": "09:00-10:40", "title": "数字信号处理"},
                {"time": "14:00-15:40", "title": "高频电路实验"},
            ]},
            {"day": "Wed", "slots": [
                {"time": "10:00-11:40", "title": "矩阵分析"},
            ]},
            {"day": "Fri", "slots": [
                {"time": "15:00-16:40", "title": "课题组周会"},
            ]},
        ],
    }


def _todos_payload() -> dict:
    return {
        "user_id": DEMO_USER_ID,
        "demo": True,
        "items": [
            {"todo_id": "demo-todo-001", "text": "整理本周导师套磁回信草稿", "done": False, "due": "2026-12-09"},
            {"todo_id": "demo-todo-002", "text": "读完 VLA Survey 摘要并记一条笔记", "done": False, "due": "2026-12-10"},
        ],
    }


def _payloads() -> dict:
    """相对路径 -> 要写入的 JSON 对象。"""
    return {
        "memories.json": _memories_payload(),
        "profile_snapshot.json": _profile_snapshot_payload(),
        "studio/modules/paper-manager/module.json": _studio_module_payload(),
        "studio/modules/paper-manager/records.json": _studio_records_payload(),
        "schedule.json": _schedule_payload(),
        "todos.json": _todos_payload(),
    }


# ---------------------------------------------------------------------------
# 公共接口
# ---------------------------------------------------------------------------


def seed(appdir: str | Path | None) -> List[Path]:
    """在 ``appdir`` 下生成一套演示假数据。幂等：重复 seed 覆盖同内容，不报错。

    :return: 本次写入的演示文件路径列表。
    """
    root = _resolve_appdir(appdir)
    root.mkdir(parents=True, exist_ok=True)

    written: List[Path] = []
    for rel, payload in _payloads().items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        written.append(target)
    return written


def clear(appdir: str | Path | None) -> List[Path]:
    """只删除本模块按 :data:`DEMO_FILES` 清单生成的演示文件。

    - 不做通配删除；``appdir`` 里既有的非演示文件保持不动；
    - 删完后仅清理 :data:`DEMO_DIRS` 中变为空的目录。

    :return: 实际删除的演示文件路径列表。
    """
    root = _resolve_appdir(appdir)
    removed: List[Path] = []

    for rel in DEMO_FILES:
        target = root / rel
        if target.exists():
            target.unlink()
            removed.append(target)

    # 自底向上删除空目录；只删清单内的目录，且目录非空则保留。
    for rel_dir in DEMO_DIRS:
        directory = root / rel_dir
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()
    return removed


def status(appdir: str | Path | None) -> dict:
    """返回演示数据落地情况。

    返回结构::

        {
            "seeded": bool,            # 全部演示文件是否齐备
            "files": {<相对路径>: bool},
        }

    注意：返回值与 CLI 输出都不包含任何真实用户数据目录的绝对路径。
    """
    root = _resolve_appdir(appdir)
    files = {rel: (root / rel).exists() for rel in DEMO_FILES}
    return {"seeded": all(files.values()), "files": files}


# ---------------------------------------------------------------------------
# 命令行入口
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="demo_data",
        description="SIU 演示数据模式：在临时 appdir 内生成 / 清除 / 检查一套自洽假数据。",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--seed", action="store_true", help="生成演示数据")
    mode.add_argument("--clear", action="store_true", help="清除本模块生成的演示数据")
    mode.add_argument("--status", action="store_true", help="检查演示数据是否齐备")
    parser.add_argument("--appdir", help="演示数据目录（必须显式传入；禁止指向真实用户数据目录）")
    args = parser.parse_args(argv)

    try:
        if args.seed:
            written = seed(args.appdir)
            print(f"seeded {len(written)} demo file(s)")
        elif args.clear:
            removed = clear(args.appdir)
            print(f"cleared {len(removed)} demo file(s)")
        else:
            report = status(args.appdir)
            print(f"seeded={str(report['seeded']).lower()}")
            for rel, exists in report["files"].items():
                print(f"  {rel}: {'present' if exists else 'missing'}")
    except DemoModePathError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
