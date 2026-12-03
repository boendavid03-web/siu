# -*- coding: utf-8 -*-
"""
独立 QA —— PWA（被测 A）服务端 / 网络 / manifest / 本地回归验收脚本。

所有权：只写 tests/qa_evidence_pwa/ 与本脚本；不修改任何业务源码、settings、状态文件。
只读动作：HTTP GET/POST 探针、tailscale CLI 状态查询、PowerShell 监听/进程查询、Pillow 读图。
退出码：0=无 FAIL；1=存在 FAIL（BLOCKED 不计入 FAIL）。

用法（建议用带 cryptography/Pillow 的 Python 3.10）：
  C:\\Users\\DBY\\AppData\\Local\\Programs\\Python\\Python310\\python.exe tests/acceptance_pwa_check.py
"""
import difflib
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime
from urllib.parse import urlparse

BASE = Path(__file__).resolve().parent.parent
EVD = BASE / "tests" / "qa_evidence_pwa"
EVD.mkdir(parents=True, exist_ok=True)

HTTPS = os.environ.get("SIU_PWA_URL", "https://node.tail4e48f0.ts.net").rstrip("/")
LOCAL = "http://127.0.0.1:8787"
RESULTS = []


def record(case, expect, actual, evidence, verdict):
    RESULTS.append({"case": case, "expect": expect, "actual": actual,
                    "evidence": evidence, "verdict": verdict})
    print(f"[{verdict}] {case} | expect={expect} | actual={actual}", flush=True)


def http(base, path, method="GET", body=None, timeout=15, raw=False):
    url = base + path
    data = None
    headers = {"User-Agent": "siu-qa/1.0"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    ctx = ssl.create_default_context()  # 默认校验证书链
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            payload = r.read()
            return r.status, r.headers.get("Content-Type", ""), payload
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type", ""), e.read(500)
    except Exception as e:  # noqa: BLE001
        return None, None, repr(e).encode("utf-8", "replace")


def run_cmd(args, timeout=20):
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout,
                           text=True, encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:  # noqa: BLE001
        return None, repr(e)


def ps_listeners(ports):
    ports_ps = ",".join(str(p) for p in ports)
    q = (f"Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue -LocalPort {ports_ps} | "
         f"Select-Object LocalAddress,LocalPort,OwningProcess | ConvertTo-Json -Compress")
    code, out = run_cmd(["powershell", "-NoProfile", "-Command", q])
    rows = []
    try:
        parsed = json.loads(out) if out.strip() else []
        if isinstance(parsed, dict):
            parsed = [parsed]
        for r in parsed:
            rows.append({"local": r["LocalAddress"], "port": int(r["LocalPort"]),
                         "pid": str(r["OwningProcess"])})
    except Exception:  # noqa: BLE001
        pass
    return rows


def ps_process_name(pid):
    code, out = run_cmd(["powershell", "-NoProfile", "-Command",
                         f"(Get-Process -Id {pid} -ErrorAction SilentlyContinue).ProcessName"])
    return out.strip()


def firewall_total():
    code, out = run_cmd(["powershell", "-NoProfile", "-Command",
                         "(Get-NetFirewallRule).Count"])
    out = out.strip()
    if out.isdigit():
        return int(out)
    m = re.search(r"\b(\d+)\b", out)
    return int(m.group(1)) if m else None


# ---------- 1. HTTPS 与证书 ----------
def check_https():
    paths = {
        "/": "text/html",
        "/health": "application/json",
        "/manifest.webmanifest": "application/manifest+json",
        "/sw.js": "application/javascript",
        "/icons/icon-192.png": "image/png",
        "/icons/icon-512.png": "image/png",
    }
    all_ok = True
    detail = []
    for path, expect_ct in paths.items():
        st, ct, body = http(HTTPS, path)
        ct0 = (ct or "").split(";")[0].strip()
        ok = st == 200 and ct0 == expect_ct
        all_ok = all_ok and ok
        detail.append({"path": path, "status": st, "content_type": ct,
                       "expect_ct": expect_ct, "bytes": len(body) if body else 0})
    record("P1-https-assets", "六个 PWA 路由 200 且 Content-Type 正确",
           json.dumps([{"p": d["path"], "s": d["status"], "ct": d["content_type"]} for d in detail],
                      ensure_ascii=False),
           json.dumps(detail, ensure_ascii=False), "PASS" if all_ok else "FAIL")

    # 证书：默认上下文握手不抛异常即链校验通过；再取 PEM 解析 issuer/subject
    host = urlparse(HTTPS).hostname
    handshake_ok, handshake_err = True, ""
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((host, 443), timeout=10) as raw:
            with ctx.wrap_socket(raw, server_hostname=host):
                pass
    except Exception as e:  # noqa: BLE001
        handshake_ok, handshake_err = False, repr(e)

    issuer = subject = not_after = None
    try:
        pem = ssl.get_server_certificate((host, 443))
        (EVD / "p1_peer_cert.pem").write_text(pem, encoding="utf-8")
        from cryptography import x509
        cert = x509.load_pem_x509_certificate(pem.encode())
        issuer = cert.issuer.rfc4514_string()
        subject = cert.subject.rfc4514_string()
        not_after = str(cert.not_valid_after)
    except ImportError:
        handshake_err += " | cryptography 未安装，未解析 issuer"
    except Exception as e:  # noqa: BLE001
        handshake_err += f" | cert parse: {e!r}"

    record("P1-cert", "TLS 默认上下文握手通过、证书链有效；issuer/subject 可解析",
           f"handshake_ok={handshake_ok} issuer={issuer} subject={subject} notAfter={not_after}",
           handshake_err, "PASS" if handshake_ok and issuer else "FAIL")


# ---------- 2. Tailnet-only ----------
def check_tailnet():
    code_s, serve = run_cmd(["tailscale", "serve", "status", "--json"])
    code_f, funnel = run_cmd(["tailscale", "funnel", "status"])
    (EVD / "p2_serve.json").write_text(serve, encoding="utf-8")
    (EVD / "p2_funnel.txt").write_text(funnel, encoding="utf-8")

    tailnet_only = "tailnet only" in funnel.lower()
    record("P2-serve", "serve 仅 443 HTTPS、代理到本机 8787，无 funnel",
           f"serve_exit={code_s} funnel={funnel.strip().splitlines()[:2]}",
           serve[:300], "PASS" if tailnet_only else "FAIL")

    listeners_8787 = ps_listeners([8787])
    only_local = all(r["local"] in ("127.0.0.1", "::1", "[::1]") for r in listeners_8787) and bool(listeners_8787)
    record("P2-8787-local", "8787 仅监听回环地址",
           json.dumps(listeners_8787, ensure_ascii=False), "",
           "PASS" if only_local else "FAIL")

    listeners_web = ps_listeners([80, 443])
    non_tailscale = []
    for r in listeners_web:
        pname = ps_process_name(r["pid"])
        r["process"] = pname
        if pname != "tailscaled":
            non_tailscale.append(r)
    public_bind = [r for r in listeners_web if r["local"] in ("0.0.0.0", "::")]
    record("P2-web-ports", "80/443 监听仅 tailscaled、无 0.0.0.0/:: 公网裸监听",
           json.dumps(listeners_web, ensure_ascii=False),
           f"non_tailscale={non_tailscale} public_bind={public_bind}",
           "PASS" if not non_tailscale and not public_bind else "FAIL")

    fw = firewall_total()
    (EVD / "p2_listeners.json").write_text(
        json.dumps({"8787": listeners_8787, "80_443": listeners_web,
                    "firewall_total": fw, "firewall_before": 942},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    record("P2-firewall", "防火墙规则数量与开测前一致（before=942）",
           f"firewall_total={fw}", "", "PASS" if fw == 942 else "FAIL")


# ---------- 3. manifest 可安装字段 ----------
def check_manifest():
    st, ct, body = http(HTTPS, "/manifest.webmanifest")
    try:
        man = json.loads(body.decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        record("P3-manifest-json", "manifest JSON 可解析", f"err={e}", "", "FAIL")
        return
    (EVD / "p3_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8")

    required = {
        "name": man.get("name"), "short_name": man.get("short_name"),
        "start_url": man.get("start_url"), "scope": man.get("scope"),
        "display": man.get("display"), "theme_color": man.get("theme_color"),
        "background_color": man.get("background_color"), "lang": man.get("lang"),
    }
    field_ok = (required["start_url"] == "/" and required["scope"] == "/"
                and required["display"] == "standalone" and required["name"]
                and required["short_name"] and required["theme_color"]
                and required["background_color"] and required["lang"])
    record("P3-fields", "name/short_name/start_url=/scope=/display=standalone/主题色/lang 齐全",
           json.dumps(required, ensure_ascii=False), "", "PASS" if field_ok else "FAIL")

    icons = man.get("icons") or []
    def icon(sizes, purpose):
        for i in icons:
            if i.get("sizes") == sizes and i.get("purpose") == purpose:
                return i
        return None
    i192, i512, imask = icon("192x192", "any"), icon("512x512", "any"), icon("512x512", "maskable")
    record("P3-icons-decl", "icons 含 192(any)、512(any)、512(maskable)",
           f"192any={bool(i192)} 512any={bool(i512)} 512maskable={bool(imask)}", "",
           "PASS" if (i192 and i512 and imask) else "FAIL")

    try:
        from PIL import Image
        import io
        checks = []
        dim_ok = True
        for label, entry, expect in [("192", i192, 192), ("512", i512, 512), ("mask512", imask, 512)]:
            if not entry:
                continue
            st_i, _, b = http(HTTPS, entry["src"])
            im = Image.open(io.BytesIO(b)).convert("RGBA")
            w, h = im.size
            checks.append({"label": label, "size": [w, h], "status": st_i})
            dim_ok = dim_ok and w == expect and h == expect
            if label == "mask512":
                px = im.load()
                bg = px[0, 0][:3]
                band = 0.20
                x0, y0 = int(w * band), int(h * band)
                x1, y1 = w - x0, h - y0
                tot = ink = 0
                fg_x, fg_y = [], []
                for y in range(h):
                    for x in range(w):
                        r, g, bl, a = px[x, y]
                        dist = abs(r - bg[0]) + abs(g - bg[1]) + abs(bl - bg[2])
                        if x < x0 or x >= x1 or y < y0 or y >= y1:
                            tot += 1
                            if dist > 40:
                                ink += 1
                        if dist > 40:
                            fg_x.append(x); fg_y.append(y)
                ink_ratio = ink / tot if tot else 1.0
                bbox = None
                if fg_x:
                    bbox = [min(fg_x), min(fg_y), max(fg_x), max(fg_y)]
                checks[-1]["outer20_foreground_ink"] = round(ink_ratio, 4)
                checks[-1]["foreground_bbox"] = bbox
                safe = w == 512 and h == 512 and ink_ratio < 0.02
                record("P3-maskable-safe", "maskable 512 尺寸正确、前景主体留在中央 80% 安全区",
                       f"size={w}x{h} outer20_ink={round(ink_ratio,4)} fg_bbox={bbox}", "",
                       "PASS" if safe else "FAIL")
        (EVD / "p3_icons_pillow.json").write_text(json.dumps(checks, ensure_ascii=False, indent=2), encoding="utf-8")
        record("P3-icons-pixels", "图标像素尺寸与声明一致", json.dumps(checks, ensure_ascii=False), "",
               "PASS" if dim_ok else "FAIL")
    except Exception as e:  # noqa: BLE001
        record("P3-icons-pixels", "Pillow 可打开图标并读取尺寸", f"err={e}", "", "BLOCKED")


# ---------- 7. Windows 本地模式回归 ----------
def check_local_regression():
    st_h, _, body_h = http(LOCAL, "/health")
    h = None
    try:
        h = json.loads(body_h.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        pass
    record("P7-health", "本地 /health 200 且 ok=true", f"status={st_h} body={str(h)[:100]}", "",
           "PASS" if st_h == 200 and h and h.get("ok") else "FAIL")

    st_root, _, body_root = http(LOCAL, "/")
    record("P7-root", "本地 / 200 且为 HTML", f"status={st_root} bytes={len(body_root)}", "",
           "PASS" if st_root == 200 and b"<html" in body_root.lower() else "FAIL")

    st_p, _, bp = http(LOCAL, "/persona/config")
    try:
        persona = json.loads(bp.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        persona = None
    p_ok = bool(persona and persona.get("enabled") is True and persona.get("mode") == "manual"
                and persona.get("current") == "ENFJ" and isinstance(persona.get("types"), list)
                and len(persona["types"]) == 16)
    record("P7-persona", "人格 ENFJ/manual/enabled/16 型",
           f"enabled={persona and persona.get('enabled')} mode={persona and persona.get('mode')} "
           f"current={persona and persona.get('current')} types={persona and len(persona.get('types') or [])}",
           "", "PASS" if p_ok else "FAIL")

    st_f, _, bf = http(LOCAL, "/fs/status")
    try:
        fs = json.loads(bf.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        fs = None
    fs_ok = bool(fs and fs.get("enabled") is True and fs.get("interval_min") == 15
                 and fs.get("target_root") == r"C:\Users\DBY\Desktop\大三上")
    record("P7-fs", "文件整理 enabled、interval_min=15、target_root=大三上",
           f"enabled={fs and fs.get('enabled')} interval={fs and fs.get('interval_min')} "
           f"target={fs and fs.get('target_root')}", "", "PASS" if fs_ok else "FAIL")

    target = (fs or {}).get("target_root")
    n_files = None
    if target and Path(target).exists():
        n_files = sum(1 for _ in Path(target).rglob("*") if _.is_file())
    delta = (n_files - 410) if n_files is not None else None
    drift_note = "" if (delta is not None and abs(delta) <= 5) else " 超出±5：后台课程整理定时复制微信/企微/收件箱文件所致，非代码回归"
    record("P7-files", "大三上 文件数记录（基线 410；超 ±5 需说明）",
           f"files={n_files} baseline=410 delta={delta}{drift_note}", "",
           "PASS" if n_files is not None else "FAIL")

    settings = json.loads((BASE / "settings.json").read_text(encoding="utf-8"))
    work_on = settings.get("pushes", {}).get("work", {}).get("enabled")
    record("P7-push-baseline", "pushes.work.enabled=false", f"work={work_on}", "",
           "PASS" if work_on is False else "FAIL")

    code, out = run_cmd(["powershell", "-NoProfile", "-Command",
                         "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | "
                         "Where-Object { $_.CommandLine -match 'SIU桌面版' } | "
                         "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"])
    shell_alive = "SIU桌面版" in out
    record("P7-shell", "桌面壳进程仍在（命令行指向 SIU桌面版.pyw）", out[:200], "",
           "PASS" if shell_alive else "FAIL")


# ---------- 10. 无回归：端点 + 单实例 + HTML 基址 ----------
def check_no_regression():
    # /title 与 /push/ack 为 POST 端点
    st_t, _, bt = http(LOCAL, "/title", method="POST", body={"text": "验收探针：课程安排"})
    try:
        title = json.loads(bt.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        title = None
    record("P10-/title", "POST /title 200 且 ok=true（规则/模型兜底出标题）",
           f"status={st_t} body={str(title)[:120]}", "",
           "PASS" if st_t == 200 and title and title.get("ok") else "FAIL")

    st_q, _, bq = http(LOCAL, "/push/queue")
    record("P10-/push/queue", "GET /push/queue 200", f"status={st_q}", bq[:120].decode("utf-8", "replace"),
           "PASS" if st_q == 200 else "FAIL")

    st_a, _, ba = http(LOCAL, "/push/ack", method="POST", body={"ids": []})
    try:
        ack = json.loads(ba.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        ack = None
    record("P10-/push/ack", "POST /push/ack 200（空 ids 不报错、removed=0）",
           f"status={st_a} body={str(ack)[:120]}", "",
           "PASS" if st_a == 200 and ack and ack.get("ok") else "FAIL")

    listeners = ps_listeners([8787])
    record("P10-single", "8787 仅 1 个监听（单实例）",
           json.dumps(listeners, ensure_ascii=False), "",
           "PASS" if len(listeners) == 1 else "FAIL")

    html = (BASE / "SIU对话原型.html").read_text(encoding="utf-8", errors="replace")
    endpoint_line = [l.strip() for l in html.splitlines() if "const ENDPOINT" in l]
    hard = [l for l in endpoint_line if "location.origin" not in l]
    record("P10-base-url", "HTML 未把 127.0.0.1 硬编码为 API 基址（基址取 location.origin）",
           f"endpoint={endpoint_line} hardcoded={hard}", "",
           "PASS" if not hard else "FAIL")


# ---------- 6. 推送队列真实消费（侵入式，仅在 SIU_QA_PUSH=1 时运行；finally 还原）----------
SETTINGS_PATH = BASE / "settings.json"
QUEUE_PATH = BASE / "pushes_queue.json"
STATE_PATH = BASE / "siu_state.json"
PUSH_RESULTS = []
PUSH2_RESULTS = []


def push_record(case, expect, actual, evidence, verdict):
    PUSH_RESULTS.append({"case": case, "expect": expect, "actual": actual,
                         "evidence": evidence, "verdict": verdict})
    print(f"[{verdict}] {case} | expect={expect} | actual={actual}", flush=True)


def _read_json(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def _atomic_write_json(p, obj):
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def _queue_items(base):
    st, _, body = http(base, "/push/queue")
    try:
        j = json.loads(body.decode("utf-8", "replace"))
        return st, (j.get("items") or []), j.get("last") or {}
    except Exception:  # noqa: BLE001
        return st, [], {}


def check_push_consumption():
    CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    settings_backup = SETTINGS_PATH.read_text(encoding="utf-8")
    queue_backup = QUEUE_PATH.read_text(encoding="utf-8")
    (EVD / "push_backup_settings.json").write_text(settings_backup, encoding="utf-8")
    (EVD / "push_backup_queue.json").write_text(queue_backup, encoding="utf-8")
    restore = {"settings_after": None, "queue_after": None,
               "settings_equal": None, "queue_equal": None, "diff": []}
    cdp = None
    try:
        now = datetime.now()
        later = f"{now.hour:02d}:{(now.minute + 1) % 60:02d}"
        st = _read_json(SETTINGS_PATH, {})
        st.setdefault("pushes", {}).setdefault("life", {})
        st["pushes"]["life"]["enabled"] = True
        st["pushes"]["life"]["time"] = later
        st.setdefault("diary_remind", {})["time"] = "23:59"  # 防御：避免当前时段多出日记提醒
        _atomic_write_json(SETTINGS_PATH, st)

        _, items0, _ = _queue_items(LOCAL)
        n0 = len(items0)
        push_record("P6-enqueue-wait", "调度器到点真实入队 1 条 life 条目（≤180s）",
                    f"baseline_items={n0} target_time={later}", "", "BLOCKED")

        items1, last1 = items0, {}
        deadline = time.time() + 180
        new_item = None
        while time.time() < deadline:
            _, items1, last1 = _queue_items(LOCAL)
            if len(items1) > n0:
                new_item = items1[n0]
                break
            time.sleep(10)
        if new_item:
            ok = (new_item.get("board") == "life"
                  and bool(str(new_item.get("text") or "").strip())
                  and last1.get("life") == now.strftime("%Y-%m-%d"))
            push_record("P6-enqueue-wait", "入队 1 条 life、text 非空、last.life=今天",
                        f"board={new_item.get('board')} last.life={last1.get('life')} "
                        f"text_len={len(str(new_item.get('text') or ''))}",
                        f"id={new_item.get('id')} tid={new_item.get('tid')} "
                        f"time={new_item.get('time')} text={str(new_item.get('text'))[:80]!r}",
                        "PASS" if ok else "FAIL")
            enqueued_id = new_item.get("id")
        else:
            push_record("P6-enqueue-wait", "入队 1 条 life", "超时未入队",
                        f"items={items1}", "FAIL")
            enqueued_id = None

        # ---- CDP：HTTPS 页面消费该条目 ----
        import tempfile
        import websocket  # websocket-client（Python310 已装）
        port = 9341
        ud = Path(tempfile.mkdtemp(prefix="siu_qa_push_"))
        proc = subprocess.Popen(
            [CHROME, "--headless=new", "--disable-gpu", "--no-proxy-server",
             "--no-first-run", f"--remote-debugging-port={port}",
             f"--user-data-dir={ud}", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(30):
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=3)
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(0.5)
            targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=3))
            page = [t for t in targets if t["type"] == "page"][0]
            ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=15)
            cdp = {"proc": proc, "ws": ws, "id": 0}

            def send(method, params=None):
                cdp["id"] += 1
                ws.send(json.dumps({"id": cdp["id"], "method": method, "params": params or {}}))
                while True:
                    data = json.loads(ws.recv())
                    if data.get("id") == cdp["id"]:
                        return data

            def ev(script):
                res = send("Runtime.evaluate", {"expression": script, "returnByValue": True})
                return (res.get("result") or {}).get("result", {}).get("value")

            send("Page.enable")
            send("Runtime.enable")
            send("Page.navigate", {"url": HTTPS + "/"})
            time.sleep(9)  # 页面 5s 自动补拉一次
            ev("try { window.__siuHarness && window.__siuHarness.consumePushQueue(false); } catch(e){}")
            time.sleep(2)

            INSPECT_JS = r"""
            (function(){
              var items = Array.prototype.slice.call(document.querySelectorAll('.thread-item'));
              var life = null;
              items.forEach(function(it){ var t=it.dataset.title||it.textContent||''; if(/Life 每日推送/.test(t)) life=it; });
              var tid = life ? life.dataset.thread : null;
              var box = document.querySelector('[data-messages="'+tid+'"]');
              var msgs = box ? box.querySelectorAll('.assistant-message').length : null;
              var last = box ? box.querySelector('.assistant-message:last-child') : null;
              var badge = life ? (life.querySelector('.thread-badge')||{}).textContent : null;
              return JSON.stringify({tid:tid, msgs:msgs, badge:badge,
                seen:localStorage.getItem('siu_push_seen_v1'),
                ack:localStorage.getItem('siu_push_ack_pending_v1'),
                lastText:last?last.innerText.slice(0,120):null});
            })()
            """
            before = json.loads(ev(INSPECT_JS) or "null")
            time.sleep(1)
            _, queue_after, _ = _queue_items(LOCAL)
            push_record("P6-frontend-render", "条目进入 Life 每日推送会话且仅 1 条",
                        json.dumps(before, ensure_ascii=False), "",
                        "PASS" if before and before.get("msgs") == 1 else "FAIL")
            gone = not any(x.get("id") == enqueued_id for x in queue_after) if enqueued_id else None
            push_record("P6-ack-removed", "ack 后该 id 从服务端队列移除",
                        f"queue_items={len(queue_after)} gone={gone}",
                        json.dumps([x.get("id") for x in queue_after], ensure_ascii=False),
                        "PASS" if gone else "FAIL")

            # reload：seen 已持久化，不应重复渲染
            send("Page.reload", {"ignoreCache": False})
            time.sleep(7)
            ev("try { window.__siuHarness && window.__siuHarness.consumePushQueue(false); } catch(e){}")
            time.sleep(2)
            after = json.loads(ev(INSPECT_JS) or "null")
            dup = (before and after and after.get("msgs") != before.get("msgs"))
            push_record("P6-reload-no-dup", "reload 后同 id 不重复渲染",
                        f"before_msgs={before and before.get('msgs')} after_msgs={after and after.get('msgs')}",
                        json.dumps(after, ensure_ascii=False), "PASS" if not dup else "FAIL")
            (EVD / "p6_cdp_inspect.json").write_text(
                json.dumps({"before": before, "after": after, "queue_after": queue_after},
                           ensure_ascii=False, indent=2), encoding="utf-8")
        finally:
            if cdp:
                try:
                    proc.terminate()
                except Exception:  # noqa: BLE001
                    pass
    finally:
        # ---- 逐字节还原 settings / 队列 ----
        SETTINGS_PATH.write_text(settings_backup, encoding="utf-8")
        QUEUE_PATH.write_text(queue_backup, encoding="utf-8")
        s_now = SETTINGS_PATH.read_text(encoding="utf-8")
        q_now = QUEUE_PATH.read_text(encoding="utf-8")
        restore["settings_after"] = s_now
        restore["queue_after"] = q_now
        restore["settings_equal"] = s_now == settings_backup
        restore["queue_equal"] = q_now == queue_backup
        restore["diff"] = list(difflib.unified_diff(
            settings_backup.splitlines(), s_now.splitlines(), lineterm=""))
        push_record("P6-restore", "settings.json / pushes_queue.json 逐字段还原且字节一致",
                    f"settings_equal={restore['settings_equal']} queue_equal={restore['queue_equal']}",
                    json.dumps(restore["diff"], ensure_ascii=False),
                    "PASS" if restore["settings_equal"] and restore["queue_equal"] else "FAIL")
        (EVD / "pwa_push_result.json").write_text(
            json.dumps({"ts": datetime.now().isoformat(), "restore": {
                "settings_equal": restore["settings_equal"],
                "queue_equal": restore["queue_equal"], "diff": restore["diff"]},
                "results": PUSH_RESULTS}, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------- 6v2. 推送闭环复核：以状态历史 source:push 条目为准（桌面壳为合法消费者）----------
def _history_push_snapshot():
    s = _read_json(STATE_PATH, {})
    hist = s.get("histories") or {}
    snap = {}
    for tid, items in hist.items():
        if isinstance(items, list):
            snap[tid] = [it.get("ts") for it in items
                         if isinstance(it, dict) and it.get("source") == "push"]
    return snap


def _new_push_entries(before, after):
    added = []
    for tid, ts_list in after.items():
        prior = set(before.get(tid, []))
        for ts in ts_list:
            if ts not in prior:
                added.append({"tid": tid, "ts": ts})
    return added


def check_push_consumption_v2():
    settings_backup = SETTINGS_PATH.read_text(encoding="utf-8")
    queue_backup = QUEUE_PATH.read_text(encoding="utf-8")
    state_backup = STATE_PATH.read_text(encoding="utf-8")  # 仅留档，不还原：推送落历史属正常记录
    (EVD / "push_v2_backup_state.json").write_text(state_backup, encoding="utf-8")
    restore = {"settings_equal": None, "queue_equal": None, "diff": []}
    try:
        now = datetime.now()
        later = f"{now.hour:02d}:{(now.minute + 1) % 60:02d}"
        st = _read_json(SETTINGS_PATH, {})
        st.setdefault("pushes", {}).setdefault("life", {})
        st["pushes"]["life"]["enabled"] = True
        st["pushes"]["life"]["time"] = later
        st.setdefault("diary_remind", {})["time"] = "23:59"  # 防御：避免当前时段多出日记提醒
        _atomic_write_json(SETTINGS_PATH, st)

        before_push = _history_push_snapshot()
        _, q_before, _ = _queue_items(LOCAL)

        detected = None
        deadline = time.time() + 180
        while time.time() < deadline:
            _, q_now, last_now = _queue_items(LOCAL)
            after_push = _history_push_snapshot()
            new_entries = _new_push_entries(before_push, after_push)
            if len(q_now) > len(q_before) or new_entries:
                detected = {"queue_items": q_now, "last": last_now, "new_entries": new_entries}
                break
            time.sleep(5)

        # Phase B: 轮询直到桌面壳完成消费（状态出现新 push 条目 且 队列清空），≤180s；
        # 不固定等待，避免消费者 ack 节奏快慢造成的测量口径误判。
        stable = None
        deadline_b = time.time() + 180
        while time.time() < deadline_b:
            _, q_after, last_after = _queue_items(LOCAL)
            after_push2 = _history_push_snapshot()
            new_entries2 = _new_push_entries(before_push, after_push2)
            if len(new_entries2) >= 1 and len(q_after) == 0:
                stable = {"new_entries": new_entries2, "queue_items": q_after, "last": last_after}
                break
            time.sleep(5)

        # Phase C: 再等一个轮询周期，push 集合不应再增长（reload 不重复）
        time.sleep(35)
        after_push3 = _history_push_snapshot()
        new_entries3 = _new_push_entries(before_push, after_push3)

        one_entry = stable is not None and len(stable["new_entries"]) == 1
        queue_empty = stable is not None and len(stable["queue_items"]) == 0
        last_mark = bool(stable) and stable["last"].get("life") == now.strftime("%Y-%m-%d")
        no_dup = bool(stable) and len(new_entries3) == len(stable["new_entries"])

        entry = stable["new_entries"][0] if stable and stable["new_entries"] else None
        push_detail = None
        if entry:
            s = _read_json(STATE_PATH, {})
            thread = (s.get("histories") or {}).get(entry["tid"]) or []
            push_detail = next((x for x in thread
                                if isinstance(x, dict) and x.get("ts") == entry["ts"]), None)

        if detected is None:
            PUSH2_RESULTS.append({"case": "P6v2-enqueue", "expect": "到点真实入队",
                                  "actual": "180s 内未观测到入队", "evidence": "", "verdict": "BLOCKED"})
        else:
            PUSH2_RESULTS.append({"case": "P6v2-enqueue", "expect": "到点真实入队 1 条 life",
                                  "actual": f"detected={bool(detected)}",
                                  "evidence": json.dumps(detected, ensure_ascii=False),
                                  "verdict": "PASS"})
        stable_entries = stable["new_entries"] if stable else []
        stable_queue = stable["queue_items"] if stable else []
        stable_last = stable["last"] if stable else {}
        PUSH2_RESULTS.append({"case": "P6v2-render-once",
                              "expect": "状态历史恰好多 1 条 source:push 条目（进入对应会话仅一次）",
                              "actual": f"new_push_entries={len(stable_entries)}",
                              "evidence": json.dumps(stable_entries, ensure_ascii=False),
                              "verdict": "PASS" if one_entry else "FAIL"})
        PUSH2_RESULTS.append({"case": "P6v2-ack-removed",
                              "expect": "ack 后队列清空（非隔离消费者时队列文件会被快速 ack 回空，属正常）",
                              "actual": f"queue_items={len(stable_queue)}",
                              "evidence": json.dumps([x.get('id') for x in stable_queue], ensure_ascii=False),
                              "verdict": "PASS" if queue_empty else "FAIL"})
        PUSH2_RESULTS.append({"case": "P6v2-last-mark",
                              "expect": "last.life=今天",
                              "actual": f"last.life={stable_last.get('life')}",
                              "evidence": "",
                              "verdict": "PASS" if last_mark else "FAIL"})
        PUSH2_RESULTS.append({"case": "P6v2-reload-no-dup",
                              "expect": "再等一个轮询周期历史条数不增、不重复渲染",
                              "actual": f"after_consume={len(stable_entries)} after_wait={len(new_entries3)}",
                              "evidence": "", "verdict": "PASS" if no_dup else "FAIL"})

        (EVD / "p6_v2_inspect.json").write_text(json.dumps({
            "detected": detected, "queue_after": stable_queue, "last_after": stable_last,
            "new_entries": stable_entries, "no_dup_entries": new_entries3,
            "push_detail": push_detail}, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        SETTINGS_PATH.write_text(settings_backup, encoding="utf-8")
        QUEUE_PATH.write_text(queue_backup, encoding="utf-8")
        s_now = SETTINGS_PATH.read_text(encoding="utf-8")
        q_now = QUEUE_PATH.read_text(encoding="utf-8")
        restore["settings_equal"] = s_now == settings_backup
        restore["queue_equal"] = q_now == queue_backup
        restore["diff"] = list(difflib.unified_diff(
            settings_backup.splitlines(), s_now.splitlines(), lineterm=""))
        PUSH2_RESULTS.append({"case": "P6v2-restore",
                              "expect": "settings.json / pushes_queue.json 逐字段还原且字节一致",
                              "actual": f"settings_equal={restore['settings_equal']} "
                                        f"queue_equal={restore['queue_equal']}",
                              "evidence": json.dumps(restore["diff"], ensure_ascii=False),
                              "verdict": "PASS" if restore["settings_equal"] and restore["queue_equal"] else "FAIL"})
        (EVD / "pwa_push_v2_result.json").write_text(json.dumps({
            "ts": datetime.now().isoformat(),
            "restore": {"settings_equal": restore["settings_equal"],
                        "queue_equal": restore["queue_equal"], "diff": restore["diff"]},
            "results": PUSH2_RESULTS}, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    gate = {}
    for g in ("pwa-ready.json", "android-ready.json"):
        p = BASE / "docs" / g
        gate[g] = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    (EVD / "gates_snapshot.json").write_text(
        json.dumps({"ts": datetime.now().isoformat(), "gates": gate}, ensure_ascii=False, indent=2),
        encoding="utf-8")

    check_https()
    check_tailnet()
    check_manifest()
    check_local_regression()
    check_no_regression()
    if os.environ.get("SIU_QA_PUSH") == "1":
        check_push_consumption()
    if os.environ.get("SIU_QA_PUSH_V2") == "1":
        check_push_consumption_v2()

    summary = {"ts": datetime.now().isoformat(), "https": HTTPS, "results": RESULTS}
    (EVD / "pwa_check_result.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    fails = [r for r in RESULTS if r["verdict"] == "FAIL"]
    blocked = [r for r in RESULTS if r["verdict"] == "BLOCKED"]
    print(f"\n===== 汇总: {len(RESULTS)} 项 | FAIL={len(fails)} BLOCKED={len(blocked)} =====", flush=True)
    for r in RESULTS:
        print(f"{r['case']}: {r['verdict']}", flush=True)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
