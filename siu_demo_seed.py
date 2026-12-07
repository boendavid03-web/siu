# -*- coding: utf-8 -*-
"""演示模式种子数据与幂等导入逻辑（全部落在演示临时目录里）。

契约计数：courses=2, tasks=3, modules=1, memories=3, reviews=1。
字段形状对齐前端真实渲染（任务行 / 课程表 / 复盘 / 记忆 / Studio 模块与记录），
保证导入后页面能真读到，而不是只写进 JSON 没人读。
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Callable

DEMO_MODULE_ID = "paper-manager"

# ---------- 任务（前端任务行：title / due / estimate / category / weight / done / priority） ----------
TASKS = [
    {
        "id": "demo-todo-001",
        "title": "整理本周导师套磁回信草稿",
        "due": "2026-12-09",
        "estimate": "30 分钟",
        "category": "科研申请",
        "weight": 3,
        "priority": "high",
        "done": False,
        "ts": int(time.time()),
    },
    {
        "id": "demo-todo-002",
        "title": "读完 VLA Survey 摘要并记一条笔记",
        "due": "2026-12-10",
        "estimate": "1 小时",
        "category": "科研论文",
        "weight": 2,
        "priority": "medium",
        "done": False,
        "ts": int(time.time()),
    },
    {
        "id": "demo-todo-003",
        "title": "完成高频电路实验报告初稿",
        "due": "2026-12-12",
        "estimate": "2 小时",
        "category": "课业作业",
        "weight": 1,
        "priority": "low",
        "done": False,
        "ts": int(time.time()),
    },
]

# ---------- 课程表（前端课表：day / time / course / weeks / teacher / room） ----------
SCHEDULE = [
    {"day": "周一", "time": "09:00-10:40", "course": "高频电子线路",
     "weeks": "第 1-16 周", "teacher": "演示教师", "room": "教学楼 A301"},
    {"day": "周三", "time": "10:00-11:40", "course": "数字信号处理",
     "weeks": "第 1-16 周", "teacher": "演示教师", "room": "教学楼 B205"},
]

# ---------- 每周复盘（前端复盘：id / weekStart / content / ts） ----------
REVIEWS = [
    {
        "id": "demo-review-001",
        "weekStart": "2026-12-01",
        "content": "这一周完成了 VLA 方向的初步调研，列出 5 篇待读论文；实验进度稍慢，下周先把高频电路报告收尾，再推进套磁材料。（演示复盘，合成数据）",
        "ts": int(time.time()),
    },
]

# ---------- 长期记忆（带来源；source=demo 便于演示界面区分） ----------
MEMORIES = [
    {
        "memory_type": "goal",
        "content": "正在准备 28 Fall 的 CS / 具身智能方向全奖 PhD 申请。",
        "source": "demo",
        "entities": ["PhD", "具身智能"],
        "importance": 0.9,
        "sensitivity": "normal",
    },
    {
        "memory_type": "semantic",
        "content": "长期关注世界模型、VLA 与机器人导航方向的论文。",
        "source": "demo",
        "entities": ["世界模型", "VLA", "机器人导航"],
        "importance": 0.6,
        "sensitivity": "normal",
    },
    {
        "memory_type": "preference",
        "content": "读论文时喜欢先看方法动机与实验结论，再决定是否细读公式。",
        "source": "demo",
        "entities": ["读论文习惯"],
        "importance": 0.5,
        "sensitivity": "normal",
    },
]

# ---------- Studio 模块：科研论文管理（标题 / 期刊会议 / 状态 / 投稿日期 / 笔记 / 链接） ----------
STUDIO_MANIFEST = {
    "id": DEMO_MODULE_ID,
    "name": "科研论文管理",
    "version": "0.1.0",
    "kind": "list",
    "board": "work",
    "description": "演示模块：跟踪在读论文与投稿状态（合成数据）。",
    "icon": "▤",
    "schema": {
        "entity": "paper",
        "label": "论文",
        "fields": [
            {"key": "title", "label": "标题", "type": "text", "required": True, "max_len": 120},
            {"key": "venue", "label": "期刊会议", "type": "text", "max_len": 120},
            {"key": "status", "label": "状态", "type": "enum",
             "options": ["在读", "撰写中", "已投稿", "愿望清单"]},
            {"key": "submitted_on", "label": "投稿日期", "type": "date"},
            {"key": "notes", "label": "笔记", "type": "long_text"},
            {"key": "link", "label": "链接", "type": "text", "max_len": 300},
        ],
    },
}

STUDIO_RECORDS = [
    {
        "title": "World Models for Embodied Agents",
        "venue": "CoRL 2026",
        "status": "在读",
        "submitted_on": "2026-11-20",
        "notes": "演示记录 1：重点看规划与长程记忆部分。",
        "link": "https://example.org/paper/1",
    },
    {
        "title": "A Survey on Vision-Language-Action Models",
        "venue": "arXiv",
        "status": "愿望清单",
        "submitted_on": "2026-11-28",
        "notes": "演示记录 2：列入下周阅读清单。",
        "link": "https://example.org/paper/2",
    },
]


def _seed_state(state_path: Path) -> dict[str, int]:
    """任务 / 课程表 / 复盘写入演示状态 JSON（幂等覆盖为同一批种子内容）。"""
    try:
        state = json_loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    state["tasks"] = [dict(t) for t in TASKS]
    state["schedule"] = [dict(s) for s in SCHEDULE]
    state["reviews"] = [dict(r) for r in REVIEWS]
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json_dumps(state), encoding="utf-8")
    return {"tasks": len(TASKS), "courses": len(SCHEDULE), "reviews": len(REVIEWS)}


def _seed_memory(store: Any) -> int:
    """幂等写入 3 条长期记忆；已存在相同正文则跳过。"""
    existing: set[str] = set()
    try:
        listed = store.list(limit=500)
        for item in (listed.get("items") or []):
            if isinstance(item, dict) and item.get("content"):
                existing.add(str(item["content"]))
    except Exception:  # noqa: BLE001 - 读取失败时按空集处理，照常写入
        existing = set()
    for mem in MEMORIES:
        if mem["content"] in existing:
            continue
        store.add(
            mem["memory_type"], mem["content"],
            source=mem["source"], entities=mem["entities"],
            importance=mem["importance"], confidence=0.9,
            sensitivity=mem["sensitivity"],
        )
    return len(MEMORIES)


def _seed_studio(store: Any, uid: str) -> int:
    """幂等创建「科研论文管理」模块与 2 条论文记录。"""
    modules = store.list_modules(uid) or []
    if not any(isinstance(m, dict) and m.get("id") == DEMO_MODULE_ID for m in modules):
        store.create_module(uid, dict(STUDIO_MANIFEST))
    try:
        existing = {r.get("title") for r in store.list_records(uid, DEMO_MODULE_ID) or []}
    except Exception:  # noqa: BLE001
        existing = set()
    for rec in STUDIO_RECORDS:
        if rec["title"] in existing:
            continue
        store.create_record(uid, DEMO_MODULE_ID, dict(rec))
    return 1


def run_seed(uid: str, *, state_path: Path, memory_store: Any,
             studio_store: Any) -> dict[str, int]:
    """执行幂等导入，返回契约计数 ``{courses, tasks, modules, memories, reviews}``。"""
    counts = {"courses": 0, "tasks": 0, "modules": 0, "memories": 0, "reviews": 1}
    state_counts = _seed_state(state_path)
    counts["tasks"] = state_counts["tasks"]
    counts["courses"] = state_counts["courses"]
    counts["reviews"] = state_counts["reviews"]
    if memory_store is not None:
        try:
            counts["memories"] = _seed_memory(memory_store)
        except Exception:  # noqa: BLE001
            counts["memories"] = 0
    if studio_store is not None:
        try:
            counts["modules"] = _seed_studio(studio_store, uid)
        except Exception:  # noqa: BLE001
            counts["modules"] = 0
    return counts


def json_dumps(obj: Any) -> str:
    import json
    return json.dumps(obj, ensure_ascii=False, indent=2)


def json_loads(text: str) -> Any:
    import json
    return json.loads(text)
