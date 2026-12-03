"""旧版 siu_state.json 记忆迁移到 2.0 记忆引擎。

契约（docs/SIU_API_CONTRACT_2.md 1.3）：
- 输入 ``state["memories"]: [{id, text, section, ts}]``；
- section → memory_type：偏好→preference、方向→semantic、方式→preference、
  状态→episodic、其他→semantic；
- 幂等：``external_id = 旧 id``，已存在则 skipped；dry_run 只统计不写；
- 批量迁移走显式事务：BEGIN/COMMIT，异常 ROLLBACK，不留半截数据。

CLI::

    python -m siu_memory.migration --state <state.json> --db <db> \
        --user-id <uid> [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, Optional

from .engine import MemoryStore

SECTION_TYPE_MAP: Dict[str, str] = {
    "偏好": "preference",
    "方向": "semantic",
    "方式": "preference",
    "状态": "episodic",
}

LEGACY_SOURCE = "legacy:siu_state"


def _section_to_type(section: Optional[str]) -> str:
    return SECTION_TYPE_MAP.get(section or "", "semantic")


def migrate_state_memories(
    store: MemoryStore, state: Dict[str, Any], *, dry_run: bool = False
) -> Dict[str, int]:
    """把旧 state 中的 memories 迁入 store。返回统计字典。"""
    items = list((state or {}).get("memories") or [])
    found = added = skipped = invalid = 0

    if not dry_run:
        store._begin()
    try:
        for item in items:
            found += 1
            legacy_id = str(item.get("id") or "").strip()
            text = str(item.get("text") or "").strip()
            if not legacy_id or not text:
                invalid += 1
                continue

            section = item.get("section")
            memory_type = _section_to_type(section)
            existing = store._fetch_by_ext(LEGACY_SOURCE, legacy_id)
            if existing is not None:
                skipped += 1
                continue

            if dry_run:
                added += 1
                continue

            store.insert_legacy(
                memory_type,
                text,
                source=LEGACY_SOURCE,
                external_id=legacy_id,
                structured={"section": section},
                entities=[],
                created_at=item.get("ts") or None,
                confidence=0.6,
            )
            added += 1

        if not dry_run:
            store._commit()
    except Exception:
        if not dry_run:
            store._rollback()
        raise

    return {
        "found": found,
        "added": added,
        "skipped": skipped,
        "invalid": invalid,
        "dry_run": dry_run,
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="SIU 旧 state 记忆迁移")
    ap.add_argument("--state", required=True, help="旧 state.json 路径")
    ap.add_argument("--db", required=True, help="SQLite 数据库路径")
    ap.add_argument("--user-id", required=True, help="目标账号 user_id")
    ap.add_argument("--dry-run", action="store_true", help="只统计不写入")
    return ap


def main(argv: Optional[list] = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    with open(args.state, encoding="utf-8") as fh:
        state = json.load(fh)
    store = MemoryStore(args.db, args.user_id)
    try:
        result = migrate_state_memories(store, state, dry_run=args.dry_run)
    finally:
        store.close()
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
