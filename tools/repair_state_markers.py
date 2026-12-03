# -*- coding: utf-8 -*-
"""清理用户状态里残留的未解析模型标记（Phase 0 修复项三）。

背景：旧前端把整段模型输出直接写进 reviews（每周复盘），模型偶尔在复盘里吐出
[[SIU_MEMORY ...]] 之类的标记，前端没有解析就存了下来，之后每次渲染都显示原始标记。

本工具：
- 默认只扫描不写盘（dry-run），输出每个文件里残留标记的位置与条数；
- --apply 时先备份原文件（backup_<文件名>.<时间戳>.bak），再清洗文本；
- 清洗不是"删掉信息"：被剥离的标记原文会存进条目内的 `_recovered_markers`，
  方便之后人工确认或重新入库；顶层写入 `_marker_repair` 记录时间与条数；
- 幂等：再跑一次不会有新变化。

用法：
    python tools/repair_state_markers.py                 # 扫描所有 user_states\*.json + siu_state.json
    python tools/repair_state_markers.py --apply         # 实际清洗（先自动备份）
    python tools/repair_state_markers.py --state user_states\siu_state_u_xxx.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
try:
    from siu_markers import strip_markers
except Exception:  # noqa: BLE001
    def strip_markers(t):  # 兜底：与 siu_markers 同规则
        return re.sub(r"\[\[SIU_[A-Z_]*(\{[\s\S]*?\})?\s*\]?\]?", "", str(t or "")).strip()

MARKER_HINT = re.compile(r"\[\[SIU_")


def _clean_text(value, where, hits):
    """返回清洗后的文本；记录命中位置。"""
    if not isinstance(value, str) or not MARKER_HINT.search(value):
        return value, None
    cleaned = strip_markers(value)
    raw = [m.group(0) for m in re.finditer(r"\[\[SIU_[A-Z_]+\s*\{[\s\S]*?\}\s*\]\]", value)]
    hits.append({"where": where, "count": len(raw), "raw": raw[:5]})
    return cleaned, {"cleaned": cleaned, "raw": raw}


def repair_state(state: dict, *, apply: bool):
    """清洗 reviews / timeline / histories / 候选池 里的残留标记。返回 (新state, 报告)。"""
    hits, changed = [], 0

    def process_item(item, where):
        nonlocal changed
        if not isinstance(item, dict):
            return item
        for field in ("content", "title", "text", "detail"):
            if field in item and isinstance(item[field], str):
                cleaned, rec = _clean_text(item[field], where + "." + field, hits)
                if rec is not None:
                    item[field] = cleaned if apply else item[field]
                    if apply:
                        bucket = item.setdefault("_recovered_markers", [])
                        for raw in rec["raw"]:
                            bucket.append({"raw": raw, "repaired_at": datetime.now().isoformat(timespec="seconds")})
                        changed += 1
        return item

    for key in ("reviews", "timeline", "candidates", "trash"):
        arr = state.get(key)
        if isinstance(arr, list):
            for i, item in enumerate(arr):
                process_item(item, "%s[%d]" % (key, i))

    for key in ("histories", "threads"):
        obj = state.get(key)
        if isinstance(obj, dict):
            for tid, arr in obj.items():
                if isinstance(arr, list):
                    for i, item in enumerate(arr):
                        process_item(item, "%s.%s[%d]" % (key, tid, i))
                elif isinstance(arr, dict):
                    for sub in ("histories", "history"):
                        subarr = arr.get(sub)
                        if isinstance(subarr, list):
                            for i, item in enumerate(subarr):
                                process_item(item, "%s.%s.%s[%d]" % (key, tid, sub, i))

    if apply and hits:
        state["_marker_repair"] = {
            "at": datetime.now().isoformat(timespec="seconds"),
            "fields_cleaned": changed,
            "markers_removed": sum(h["count"] for h in hits),
        }
    return state, {"hits": hits, "fields_cleaned": changed,
                   "markers_removed": sum(h["count"] for h in hits)}


def _targets(args) -> list:
    if args.state:
        return [Path(args.state)]
    out = []
    legacy = ROOT / "siu_state.json"
    if legacy.exists():
        out.append(legacy)
    udir = ROOT / "user_states"
    if udir.is_dir():
        out.extend(sorted(udir.glob("siu_state_*.json")))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="清理状态文件里残留的 [[SIU_...]] 标记")
    ap.add_argument("--state", help="指定单个状态文件；缺省扫描 siu_state.json 与 user_states/*.json")
    ap.add_argument("--apply", action="store_true", help="实际写盘（默认只扫描）")
    args = ap.parse_args(argv)

    files = _targets(args)
    if not files:
        print("没有找到状态文件")
        return 1
    total_markers, total_fields = 0, 0
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            print("[跳过] %s：读取失败（%s）" % (path, e))
            continue
        new_state, report = repair_state(data, apply=args.apply)
        total_markers += report["markers_removed"]
        total_fields += report["fields_cleaned"]
        print("[%s] %s：命中 %d 处字段，共 %d 条标记" % (
            "已清洗" if args.apply else "扫描", path, len(report["hits"]), report["markers_removed"]))
        for h in report["hits"]:
            print("    - %s ×%d" % (h["where"], h["count"]))
        if args.apply and report["hits"]:
            bak = path.with_name("backup_%s.%s.bak" % (path.name, time.strftime("%Y%m%d_%H%M%S")))
            bak.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
            tmp = path.with_name(path.name + ".tmp-repair")
            tmp.write_text(json.dumps(new_state, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
            print("    已备份到 %s" % bak)
    print("合计：%d 处字段，%d 条残留标记%s" % (
        total_fields, total_markers, "（已写盘）" if args.apply else "（未写盘，加 --apply 才会修改）"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
