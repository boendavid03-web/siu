# -*- coding: utf-8 -*-
"""
QA 状态清理：仅移除本次验收在 siu_state.json 中新增的线程（titles/histories/threadMeta/threads），
保留基线既有线程与静态会话；newCount 还原到基线值。清理后与 baseline_siu_state.json 比对。
基线备份位于本脚本同级 qa_evidence/baseline_siu_state.json。
运行：python.exe tests/qa_state_cleanup.py
"""
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
STATE = BASE / "siu_state.json"
EVID = Path(__file__).resolve().parent / "qa_evidence"
BASELINE = EVID / "baseline_siu_state.json"


def main():
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    state = json.loads(STATE.read_text(encoding="utf-8"))

    bt = set(baseline.get("titles", {}))
    ct = set(state.get("titles", {}))
    added = sorted(ct - bt)
    removed = sorted(bt - ct)
    print(f"基线标题 {len(bt)}，当前 {len(ct)}；本次新增 {len(added)}，缺失 {len(removed)}")
    if removed:
        print(f"[警告] 基线存在但当前缺失：{removed}（不补回，仅提示）")

    for tid in added:
        state.get("titles", {}).pop(tid, None)
        state.get("histories", {}).pop(tid, None)
        state.get("threadMeta", {}).pop(tid, None)

    # 以基线 threads 为准：保留仍存在于 titles 的基线条目，剔除本次新增条目
    after_titles = set(state.get("titles", {}))
    kept = []
    for item in baseline.get("threads", []):
        tid = item.get("id") if isinstance(item, dict) else item
        if tid in after_titles and tid not in added:
            kept.append(item)
    for item in state.get("threads", []):
        tid = item.get("id") if isinstance(item, dict) else item
        if tid in after_titles and tid not in added and not any(
            (x.get("id") if isinstance(x, dict) else x) == tid for x in kept):
            kept.append(item)
    state["threads"] = kept

    # newCount 还原基线
    state["newCount"] = baseline.get("newCount", state.get("newCount"))

    # 清理后比对
    after_titles = set(state.get("titles", {}))
    missing = sorted(bt - after_titles)
    extra = sorted(after_titles - bt)
    print(f"清理后标题 {len(after_titles)}；相对基线缺失 {missing}；多余 {extra}")

    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print("已写回 siu_state.json")

    ok = not missing and not extra
    print("RESULT", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
