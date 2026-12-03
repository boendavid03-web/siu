# -*- coding: utf-8 -*-
"""SIU 每日推送 / 标题接口验收与回归脚本（标准库，只读为主）。

覆盖：
  T01 py_compile 语法检查（siu_deepseek_proxy.py）
  T02 GET  /health                     -> 200 ok=true
  T03 GET  /push/queue                 -> 200 {ok, items[], last{}}
  T04 POST /title 五条样例             -> 200，标题 3~8 字、无标点引号，source ∈ {model, rule}
  T05 POST /title 规则兜底（离线直调） -> 清空 key 后 generate_title 仍返回合规标题，source=rule
  T06 POST /push/ack 异常输入          -> 空 ids / 未知 id 返回 200 removed=0；非数组 / 非法 JSON 返回 400，不 500
  T07 POST /push/ack 已知条目移除      -> 入队一条临时条目后 ack，removed=1 且再次 GET 不再出现

说明：
  - 定时到点推送（调度器真实触发）受系统时钟与 30s 轮询周期约束，本脚本不临时改 settings 时间；
    端到端到点入队/不重复/页面开着只跳过通知 的人工复跑步骤见 docs/siu-daily-push.md。
  - 本脚本默认不写 settings.json；--restore 会把 settings.json 与 pushes_queue.json
    从本次改动前的备份还原（备份名见下方常量）。

用法：
  python push_title_check.py                 # 跑全部在线 + 离线检查，打印 PASS/FAIL
  python push_title_check.py --no-wait       # 同默认（保留参数位，便于 CI 风格调用）
  python push_title_check.py --restore       # 还原 settings.json / pushes_queue.json 到备份
  python push_title_check.py --json-out P    # 同时把 JSON 摘要写到路径 P
退出码：0 全部 PASS；1 存在 FAIL；2 环境前置缺失。
"""
import argparse
import importlib.util
import io
import json
import os
import py_compile
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# ---------------------------------------------------------------- 路径常量
PROJ = Path(r"%USERPROFILE%\Desktop\SIU-lines\ui-prototype")
PROXY = PROJ / "siu_deepseek_proxy.py"
SETTINGS = PROJ / "settings.json"
QUEUE = PROJ / "pushes_queue.json"
BACKUP_SETTINGS = PROJ / "backup_settings_before_push_20261127.json"
BACKUP_QUEUE = PROJ / "backup_pushes_queue_before_push_20261127.json"
BASE = "http://127.0.0.1:8787"

TITLE_BAD = re.compile(r"[\s\"“”‘’'《》.。,，:：;；!！?？、/\\()（）\[\]【】\-—_…·]")

TITLE_SAMPLES = [
    ("课程作业", "通信原理实验报告 QPSK 调制那部分一直调不对，载波同步怎么都通不过"),
    ("情绪", "最近好焦虑，论文还没动笔，睡眠也很差，总觉得来不及了"),
    ("规划", "帮我梳理下 28Fall 选校和 PhD 套磁的时间线，还要准备哪些材料"),
    ("短句", "睡不着"),
    ("超长句", ("今天把高频电路作业又检查了一遍，三极管静态工作点算出来还是不对，"
               "明天要找助教问一下，顺便把信号与系统的习题第三章做完，"
               "下午还有智能光电的课，晚上打算跑五公里，回来再写三句话日记，"
               "周末要整理大三上的课程文件夹，看看哪些报告该归档，哪些还在拖。") * 20),
]

results = []  # (case, ok, detail)


def record(case, ok, detail=""):
    results.append((case, bool(ok), detail))
    print(("[PASS] " if ok else "[FAIL] ") + case + ("  " + detail if detail else ""))


def http(method, path, body=None, timeout=15):
    """返回 (status, dict)；非 2xx 也读取 body，绝不抛 500 给上层掩盖。"""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data,
                                 headers={"Content-Type": "application/json"}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", "replace")
            return e.code, json.loads(raw) if raw else {}
        except Exception:  # noqa: BLE001
            return e.code, {"error": "unparsed"}
    except Exception as e:  # noqa: BLE001
        return 0, {"error": str(e)[:160]}


def valid_title(t):
    return isinstance(t, str) and 3 <= len(t) <= 8 and TITLE_BAD.search(t) is None


def restore_backups():
    if BACKUP_SETTINGS.exists():
        shutil.copyfile(BACKUP_SETTINGS, SETTINGS)
        print("restored settings.json <-", BACKUP_SETTINGS.name)
    if BACKUP_QUEUE.exists():
        shutil.copyfile(BACKUP_QUEUE, QUEUE)
        print("restored pushes_queue.json <-", BACKUP_QUEUE.name)


def check_compile():
    try:
        py_compile.compile(str(PROXY), doraise=True)
        record("T01 py_compile", True, PROXY.name)
    except py_compile.PyCompileError as e:
        record("T01 py_compile", False, str(e)[:160])


def check_health():
    status, data = http("GET", "/health", timeout=5)
    record("T02 GET /health", status == 200 and data.get("ok") is True,
           "status=%s key=%s" % (status, data.get("key_configured")))


def check_queue():
    status, data = http("GET", "/push/queue", timeout=5)
    ok = status == 200 and data.get("ok") is True and isinstance(data.get("items"), list) \
        and isinstance(data.get("last"), dict)
    record("T03 GET /push/queue", ok, "items=%d" % len(data.get("items", [])))


def check_title_live():
    for tag, text in TITLE_SAMPLES:
        t0 = time.time()
        status, data = http("POST", "/title", {"text": text[:2000]}, timeout=15)
        dt = int((time.time() - t0) * 1000)
        title = data.get("title", "")
        source = data.get("source", "")
        ok = status == 200 and source in ("model", "rule") and valid_title(title)
        record("T04 /title [%s]" % tag, ok,
               "title=%r source=%s len=%d latency_ms=%d" % (title, source, len(title), dt))


def check_title_rule_offline():
    """离线直调：清空内存 key，强制走规则兜底，验证合规性。"""
    if not PROXY.exists():
        record("T05 /title 规则兜底(离线)", False, "proxy 不存在")
        return
    try:
        spec = importlib.util.spec_from_file_location("siu_proxy", str(PROXY))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.CONFIG["api_key"] = ""  # 强制无 key，走 rule
        bad = []
        for tag, text in TITLE_SAMPLES:
            r = mod.generate_title(text)
            if not (r.get("source") == "rule" and valid_title(r.get("title", ""))):
                bad.append((tag, r))
        record("T05 /title 规则兜底(离线)", not bad,
               "all rule 合规" if not bad else "bad=%r" % bad[:2])
    except Exception as e:  # noqa: BLE001
        record("T05 /title 规则兜底(离线)", False, str(e)[:160])


def check_ack_abnormal():
    cases = [
        ("空 ids", {"ids": []}, 200),
        ("未知 id", {"ids": ["p_nonexistent_check"]}, 200),
        ("非数组", {"ids": "p123"}, 400),
        ("非法 JSON", None, 400),
    ]
    for tag, body, expect in cases:
        if body is None:
            req = urllib.request.Request(BASE + "/push/ack", data=b"not-json",
                                         headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    status, data = resp.status, {}
            except urllib.error.HTTPError as e:
                status, data = e.code, {}
            except Exception as e:  # noqa: BLE001
                status, data = 0, {"error": str(e)[:120]}
        else:
            status, data = http("POST", "/push/ack", body, timeout=5)
        ok = status == expect and status != 500
        record("T06 /push/ack [%s]" % tag, ok, "status=%s body=%s" % (status, data))


def check_ack_roundtrip():
    """入队一条临时条目 -> ack 移除 -> 再次 GET 不出现；结束后清空临时条目。"""
    raw_path = QUEUE
    try:
        queue = json.loads(raw_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        queue = {"last": {}, "items": []}
    queue.setdefault("items", [])
    fake = {"id": "p_test_roundtrip", "board": "life", "tid": "today",
            "time": "00:00", "text": "测试临时条目，验收后移除", "ts": int(time.time() * 1000)}
    queue["items"].append(fake)
    queue["items"] = queue["items"][-30:]
    # 直写原始队列文件（信封字段 ok/items/last 仅为 HTTP 响应层，不落盘）
    tmp = raw_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(queue, ensure_ascii=False), encoding="utf-8")
    tmp.replace(raw_path)

    status, data = http("POST", "/push/ack", {"ids": ["p_test_roundtrip"]}, timeout=5)
    removed = data.get("removed")
    status2, queue2 = http("GET", "/push/queue", timeout=5)
    still = any(it.get("id") == "p_test_roundtrip" for it in queue2.get("items", []))
    ok = status == 200 and removed == 1 and not still
    record("T07 /push/ack 移除往返", ok, "status=%s removed=%s still_present=%s" % (status, removed, still))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--restore", action="store_true", help="还原 settings.json / pushes_queue.json 到备份")
    ap.add_argument("--no-wait", action="store_true", help="保留参数位；脚本本身不等待调度周期")
    ap.add_argument("--json-out", default="", help="把 JSON 摘要写到指定路径")
    args = ap.parse_args()

    if args.restore:
        restore_backups()

    if not PROXY.exists():
        print("环境前置缺失：找不到", PROXY)
        return 2

    check_compile()
    check_health()
    check_queue()
    check_title_live()
    check_title_rule_offline()
    check_ack_abnormal()
    check_ack_roundtrip()

    # 收尾：T07 临时条目已被 ack；若队列里还残留测试 id，清掉
    _, queue = http("GET", "/push/queue", timeout=5)
    leftover = [it for it in queue.get("items", []) if str(it.get("id", "")).startswith("p_test")]
    if leftover:
        http("POST", "/push/ack", {"ids": [it["id"] for it in leftover]}, timeout=5)

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print("\n汇总: %d/%d PASS" % (passed, total))

    if args.json_out:
        summary = {"passed": passed, "total": total,
                   "results": [{"case": c, "ok": o, "detail": d} for c, o, d in results]}
        Path(args.json_out).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
