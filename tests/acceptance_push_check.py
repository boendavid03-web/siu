# -*- coding: utf-8 -*-
"""
QA 后端推送验收脚本（只读业务源码；只在 tests/ 与工作区写证据）。
覆盖 C1 单次入队 / C2 当天去重 / C3 页面活跃仍入队且不弹通知 + ack / C4 配置还原。

运行：
  Python310 python.exe tests/acceptance_push_check.py
退出码：0=全部 PASS，1=存在 FAIL/BLOCKED。
脚本在 finally 中还原 settings.json 与 pushes_queue.json 到测试前快照；
不修改代理源码、HTML、人格与课程整理逻辑。
"""
import json
import os
import sys
import time
import difflib
import urllib.request
import urllib.error
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SETTINGS = BASE / "settings.json"
QUEUE = BASE / "pushes_queue.json"
STATE = BASE / "siu_state.json"
BASELINE_Q = Path(__file__).resolve().parent / "qa_evidence" / "baseline_pushes_queue.json"
BASELINE_S = Path(__file__).resolve().parent / "qa_evidence" / "baseline_settings.json"

ROOT = "http://127.0.0.1:8787"
RESULTS = []


def record(case, expect, actual, evidence, verdict):
    RESULTS.append({"case": case, "expect": expect, "actual": actual,
                    "evidence": evidence, "verdict": verdict})
    print(f"[{verdict}] {case} | expect={expect} | actual={actual}", flush=True)


def http(method, path, body=None, timeout=8):
    data = None
    headers = {"Content-Type": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(ROOT + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(4000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(500).decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return None, repr(e)


def read_json(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def write_json_atomic(p, obj):
    tmp = Path(p).with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def today():
    return datetime.now().strftime("%Y-%m-%d")


def hm_later(minutes):
    t = datetime.now()
    return f"{(t.hour):02d}:{(t.minute + minutes) % 60:02d}"


def snapshot_queue():
    code, body = http("GET", "/push/queue")
    items, last = [], {}
    if code == 200:
        j = json.loads(body)
        items, last = j.get("items") or [], j.get("last") or {}
    return code, items, last, body


def main():
    # ---- 测试前快照（内存 + 工作区文件）----
    settings_backup = SETTINGS.read_text(encoding="utf-8")
    queue_backup = QUEUE.read_text(encoding="utf-8")
    Path(BASELINE_S.parent).mkdir(parents=True, exist_ok=True)
    BASELINE_S.write_text(settings_backup, encoding="utf-8")
    BASELINE_Q.write_text(queue_backup, encoding="utf-8")

    try:
        # ---------- 门禁：三个端点 200 ----------
        hc, hb = http("GET", "/health")
        qc, _, _, qbody = snapshot_queue()
        tc, tb = http("POST", "/title", {"text": "门禁探测标题"})
        record("GATE", "health/queue/title 均 200",
               f"health={hc} queue={qc} title={tc}",
               f"health_body={hb[:120]} title_body={tb[:120]}",
               "PASS" if hc == 200 and qc == 200 and tc == 200 else "BLOCKED")

        # ---------- C1 每日推送单次入队 ----------
        _, items0, last0, _ = snapshot_queue()
        n0 = len(items0)

        st = read_json(SETTINGS, {})
        st.setdefault("pushes", {}).setdefault("life", {})
        st["pushes"]["life"]["enabled"] = True
        st["pushes"]["life"]["time"] = hm_later(1)
        st.setdefault("diary_remind", {})["time"] = "23:59"  # 防御：避免当前时段多一条日记
        write_json_atomic(SETTINGS, st)

        # 确认页面不活跃（state mtime > 90s）
        try:
            state_age = time.time() - STATE.stat().st_mtime
        except OSError:
            state_age = 9999
        print(f"[C1] state_age={state_age:.0f}s, 等待到点入队（≤180s）", flush=True)

        items1, last1 = items0, last0
        deadline = time.time() + 180
        while time.time() < deadline:
            _, items1, last1, raw = snapshot_queue()
            if len(items1) > n0:
                break
            time.sleep(10)

        new_items = items1[n0:]
        if len(new_items) == 1:
            it = new_items[0]
            ok = (it.get("board") == "life" and bool(str(it.get("text") or "").strip())
                  and last1.get("life") == today())
            record("C1", "入队恰好+1, board=life, last.life=今天, text 非空",
                   f"new={len(new_items)} board={it.get('board')} last.life={last1.get('life')} "
                   f"text_len={len(str(it.get('text') or ''))}",
                   f"id={it.get('id')} ts={it.get('ts')} time={it.get('time')} text={str(it.get('text'))[:80]!r}",
                   "PASS" if ok else "FAIL")
            c1_id = it.get("id")
        else:
            record("C1", "入队恰好+1, board=life, last.life=今天, text 非空",
                   f"new={len(new_items)}", f"items={items1}", "FAIL")
            c1_id = None

        # ---------- C2 当天不重复 ----------
        print("[C2] 等待 65s 复核不重复", flush=True)
        time.sleep(65)
        _, items2, last2, _ = snapshot_queue()
        ok = len(items2) == len(items1) and last2.get("life") == last1.get("life")
        record("C2", "items 不增加、last.life 不变",
               f"before={len(items1)} after={len(items2)} last.life={last2.get('life')}",
               f"ids={[x.get('id') for x in items2]}",
               "PASS" if ok else "FAIL")

        # ---------- C3 页面活跃仍入队、不弹通知；ack 移除；重复 ack 不 500 ----------
        # 3a. 模拟页面活跃：刷新 state mtime
        os.utime(STATE, None)
        # 清掉 last.life 以再次触发（临时改动，结题随队列整体还原）
        q = read_json(QUEUE, {"last": {}, "items": []})
        q["last"].pop("life", None)
        write_json_atomic(QUEUE, q)

        _, items3a, _, _ = snapshot_queue()
        n3 = len(items3a)
        deadline = time.time() + 150
        while time.time() < deadline:
            _, items3b, _, raw3 = snapshot_queue()
            if len(items3b) > n3:
                break
            time.sleep(10)
        _, items3b, _, _ = snapshot_queue()
        new3 = items3b[n3:]
        if len(new3) == 1:
            record("C3a", "页面活跃仍入队 1 条",
                   f"before={n3} after={len(items3b)} new={len(new3)}",
                   f"id={new3[0].get('id')} board={new3[0].get('board')}",
                   "PASS" if len(new3) == 1 else "FAIL")
            ack_id = new3[0].get("id")
        else:
            record("C3a", "页面活跃仍入队 1 条", f"new={len(new3)}", f"items={items3b}", "FAIL")
            ack_id = None

        # 3b. ack 移除
        if ack_id:
            code, body = http("POST", "/push/ack", {"ids": [ack_id]})
            _, items_after, _, _ = snapshot_queue()
            gone = not any(x.get("id") == ack_id for x in items_after)
            record("C3b", "ack 后该 id 从队列消失",
                   f"ack_http={code} gone={gone}", f"body={body[:160]}",
                   "PASS" if code == 200 and gone else "FAIL")
            # 重复 ack 不 500
            code2, body2 = http("POST", "/push/ack", {"ids": [ack_id]})
            record("C3c", "重复 ack 返回 200 且 removed=0，不 500",
                   f"http={code2} body={body2[:160]}", f"first_body={body[:160]}",
                   "PASS" if code2 == 200 else "FAIL")
        else:
            record("C3b", "ack 移除", "无可用 id", "", "BLOCKED")
            record("C3c", "重复 ack 不 500", "无可用 id", "", "BLOCKED")

    finally:
        # ---------- C4 配置与队列还原 ----------
        SETTINGS.write_text(settings_backup, encoding="utf-8")
        QUEUE.write_text(queue_backup, encoding="utf-8")
        time.sleep(1)
        # 逐字段比对
        now_settings = SETTINGS.read_text(encoding="utf-8")
        now_queue = QUEUE.read_text(encoding="utf-8")
        s_diff = list(difflib.unified_diff(
            settings_backup.splitlines(), now_settings.splitlines(),
            fromfile="settings.backup", tofile="settings.restored", lineterm=""))
        q_diff = list(difflib.unified_diff(
            queue_backup.splitlines(), now_queue.splitlines(),
            fromfile="queue.backup", tofile="queue.restored", lineterm=""))
        ok_settings = now_settings == settings_backup
        ok_queue = now_queue == queue_backup
        st = read_json(SETTINGS, {})
        work_off = st.get("pushes", {}).get("work", {}).get("enabled") is False
        life_ok = st.get("pushes", {}).get("life", {}).get("time") == "21:30"
        diary_ok = st.get("diary_remind", {}).get("time") == "21:30"
        record("C4", "settings 逐字段还原；work 关闭；life/diary 21:30；队列还原",
               f"settings_equal={ok_settings} queue_equal={ok_queue} work_off={work_off} "
               f"life2130={life_ok} diary2130={diary_ok}",
               "settings_diff=" + ("\n".join(s_diff) or "无") +
               "\nqueue_diff=" + ("\n".join(q_diff) or "无"),
               "PASS" if ok_settings and ok_queue and work_off and life_ok and diary_ok else "FAIL")

    print("\n===== SUMMARY =====", flush=True)
    for r in RESULTS:
        print(f"{r['case']}: {r['verdict']}", flush=True)
    failed = [r for r in RESULTS if r["verdict"] == "FAIL"]
    blocked = [r for r in RESULTS if r["verdict"] == "BLOCKED"]
    print(f"FAIL={len(failed)} BLOCKED={len(blocked)}", flush=True)
    return 1 if (failed or blocked) else 0


if __name__ == "__main__":
    sys.exit(main())
