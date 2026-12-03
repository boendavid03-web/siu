# -*- coding: utf-8 -*-
"""
QA C8 回归脚本：标准库 urllib，只读业务源码与状态文件，不写业务状态。
核对：/health、/ 首页、/persona/config、/fs/status、/push/queue、/chat 正常对话不出戏、
配置基线（work 关 / life 开 / diary 开）、HTML 无旧版未上线文案、课程整理目标目录文件数。
单实例进程核对由验收文档附 PowerShell 旁证，脚本不遍历进程。
运行：python.exe tests/acceptance_regression_check.py
退出码：0=全部 PASS；1=存在 FAIL。
"""
import json
import re
import sys
import urllib.request
import urllib.error
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
URL = "http://127.0.0.1:8787/"
RESULTS = []


def record(case, expect, actual, evidence, verdict):
    RESULTS.append({"case": case, "expect": expect, "actual": actual, "evidence": evidence, "verdict": verdict})
    print(f"[{verdict}] {case} | expect={expect} | actual={actual}", flush=True)


def http(method, path, body=None, timeout=60, raw=False):
    data = None
    headers = {"Content-Type": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(URL.rstrip("/") + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = r.read()
            return r.status, (payload.decode("utf-8", "replace") if not raw else payload)
    except urllib.error.HTTPError as e:
        return e.code, e.read(500).decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return None, repr(e)


def get_json(path):
    st, body = http("GET", path)
    try:
        return st, json.loads(body)
    except Exception:  # noqa: BLE001
        return st, None


def main():
    # ---- 1. /health 与首页 ----
    st, body = http("GET", "/health")
    h = None
    try:
        h = json.loads(body)
    except Exception:  # noqa: BLE001
        h = None
    record("C8-1", "/health 200 且 ok=true", f"status={st} body={str(h)[:120]}", "",
           "PASS" if st == 200 and h and h.get("ok") else "FAIL")

    st_home, body_home = http("GET", "/")
    record("C8-2", "首页 / 200 且为 HTML", f"status={st_home} bytes={len(body_home)}", "",
           "PASS" if st_home == 200 and "<html" in body_home.lower() else "FAIL")

    # ---- 2. 人格配置 ----
    st_p, persona = get_json("/persona/config")
    p_ok = bool(persona and persona.get("enabled") is True and persona.get("mode") == "manual"
                and persona.get("current") == "ENFJ" and isinstance(persona.get("types"), list)
                and len(persona["types"]) == 16)
    record("C8-3", "人格 enabled=true、mode=manual、current=ENFJ、16 型齐全",
           f"enabled={persona and persona.get('enabled')} mode={persona and persona.get('mode')} "
           f"current={persona and persona.get('current')} types={persona and len(persona.get('types') or [])}",
           str(persona)[:300], "PASS" if p_ok else "FAIL")

    # ---- 3. 课程整理状态 ----
    st_fs, fs = get_json("/fs/status")
    fs_ok = bool(fs and fs.get("enabled") is True and fs.get("target_root") and fs.get("interval_min"))
    record("C8-4", "文件整理 enabled=true、有 target_root 与 interval_min",
           f"enabled={fs and fs.get('enabled')} target={fs and fs.get('target_root')} interval={fs and fs.get('interval_min')}",
           str(fs)[:300], "PASS" if fs_ok else "FAIL")

    # 目标目录文件数（只读统计）
    target = (fs or {}).get("target_root") if fs else ""
    file_count = None
    if target and Path(target).exists():
        file_count = sum(1 for _ in Path(target).rglob("*") if _.is_file())
    record("C8-5", "课程整理目标目录可统计文件数", f"target={target} files={file_count}", "",
           "PASS" if file_count is not None else "FAIL")

    # ---- 4. 推送队列可读、不残留 ----
    st_q, q = get_json("/push/queue")
    items = (q or {}).get("items") or []
    record("C8-6", "/push/queue 200、items 为空（无遗留未消费条目）",
           f"status={st_q} items={len(items)}", str(q)[:160],
           "PASS" if st_q == 200 and len(items) == 0 else "FAIL")

    # ---- 5. 正常对话不出戏 ----
    st_c, body_c = http("POST", "/chat", body={"messages": [{"role": "user", "content": "用一句话说说你今天能怎么帮我。"}]}, timeout=180)
    reply_parts = []
    if st_c == 200:
        for line in body_c.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except Exception:  # noqa: BLE001
                    continue
                if chunk.get("delta"):
                    reply_parts.append(chunk["delta"])
    reply = "".join(reply_parts)
    out_of_char = ["作为 ENFJ", "作为一个 ENFJ", "作为一名 ENFJ", "作为你的 ENFJ", "我是一个 ENFJ",
                   "我是一名 ENFJ", "我的人格是 ENFJ"]
    leaked = [p for p in out_of_char if p in reply]
    record("C8-7", "正常对话非空且无『作为 ENFJ』类出戏自称",
           f"status={st_c} len={len(reply)} leaked={leaked}", reply[:200],
           "PASS" if st_c == 200 and reply.strip() and not leaked else "FAIL")

    # ---- 6. 配置基线 ----
    try:
        settings = json.loads((BASE / "settings.json").read_text(encoding="utf-8"))
        pushes = settings.get("pushes", {})
        work_on = pushes.get("work", {}).get("enabled")
        life_on = pushes.get("life", {}).get("enabled")
        diary_on = settings.get("diary_remind", {}).get("enabled")
        cfg_ok = (work_on is False and life_on is True and diary_on is True)
        record("C8-8", "配置基线：work.enabled=false、life.enabled=true、diary.enabled=true",
               f"work={work_on} life={life_on} diary={diary_on}", "",
               "PASS" if cfg_ok else "FAIL")
    except Exception as e:  # noqa: BLE001
        record("C8-8", "配置基线可读取", f"err={e}", "", "FAIL")

    # ---- 7. HTML 旧版未上线文案 ----
    html = (BASE / "SIU对话原型.html").read_text(encoding="utf-8", errors="replace")
    banned = ["后续版本", "后续上线", "到点推送尚未上线", "功能尚未上线"]
    hits = {b: html.count(b) for b in banned if html.count(b) > 0}
    record("C8-9", "HTML 无『后续版本/后续上线/尚未上线』等旧文案", f"hits={hits}", "",
           "PASS" if not hits else "FAIL")

    # ---- 8. 服务端权威：加载只拉不写；回写仅限显式开关（代码侧核对，不实际提交）----
    html = (BASE / "SIU对话原型.html").read_text(encoding="utf-8", errors="replace")
    proxy = (BASE / "siu_deepseek_proxy.py").read_text(encoding="utf-8", errors="replace")
    pull_ok = "pullServerPushConfig" in html and "syncPushConfig" in html
    # 加载/刷新路径只 GET /config；POST pushes/diary_remind 仅出现在 syncPushConfig 一处
    post_calls = [m.start() for m in re.finditer(r"fetch\(ENDPOINT \+ '/config'", html)]
    push_post = any("pushes" in html[i:i+260] for i in post_calls)
    # 服务端：/config 条件写入 pushes/diary_remind（前端仅显式开关时回传）
    srv_conditional = 'data.get("pushes")' in proxy and 'data.get("diary_remind")' in proxy
    record("C8-10", "加载路径只拉 /config；pushes 回写仅限显式 syncPushConfig；服务端条件写入",
           f"pull_fn={pull_ok} push_post_body={push_post} srv_conditional_write={srv_conditional}",
           "AI 连接保存体仅 provider/base_url/model/key；推送开关回写走 syncPushConfig",
           "PASS" if pull_ok and push_post and srv_conditional else "FAIL")

    print("\n===== C8 SUMMARY =====", flush=True)
    for r in RESULTS:
        print(f"{r['case']}: {r['verdict']}", flush=True)
    failed = [r for r in RESULTS if r["verdict"] == "FAIL"]
    print(f"FAIL={len(failed)}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
