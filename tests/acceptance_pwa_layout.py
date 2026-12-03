# -*- coding: utf-8 -*-
"""
独立 QA —— 移动端布局（项 5）与 Service Worker 运行态（项 4）验收。

被测 A 已自行用 QtWebEngine 跑过本地布局；本脚本为独立实现，不复用 A 的探针。
本机 QtWebEngine offscreen 加载页面存在回调抖动/视口为 0 的问题，且远程 ts.net 会被
系统代理干扰；故几何与 SW 运行态统一走 Chrome headless + DevTools Protocol（websocket-client）。
另比对本地与 HTTPS 首页 HTML 字节一致，证明本地服务端未给 HTTPS 下发不同页面。

只读动作：加载页面、读取几何/缓存/控制器状态；不提交表单、不改业务状态。

用法：
  py310 tests/acceptance_pwa_layout.py
"""
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from datetime import datetime
from urllib.parse import urlparse

BASE = Path(__file__).resolve().parent.parent
EVD = BASE / "tests" / "qa_evidence_pwa"
EVD.mkdir(parents=True, exist_ok=True)

LOCAL = "http://127.0.0.1:8787/"
HTTPS = os.environ.get("SIU_PWA_URL", "https://node.tail4e48f0.ts.net/")
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

RESULTS = []


def record(case, expect, actual, evidence, verdict):
    RESULTS.append({"case": case, "expect": expect, "actual": actual,
                    "evidence": evidence, "verdict": verdict})
    print(f"[{verdict}] {case} | expect={expect} | actual={actual}", flush=True)


# ---------------- CDP 封装 ----------------
class CDP:
    def __init__(self, port=9334):
        import tempfile
        import websocket
        self.port = port
        self.ud = Path(tempfile.mkdtemp(prefix="siu_qa_cdp_"))
        self.proc = subprocess.Popen(
            [CHROME, "--headless=new", "--disable-gpu", "--no-proxy-server", "--no-first-run",
             f"--remote-debugging-port={port}", f"--user-data-dir={self.ud}", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.ws = None
        self.id = 0

    def connect(self):
        import websocket  # websocket-client
        for _ in range(30):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/version", timeout=3):
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.5)
        targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json", timeout=3))
        page = [t for t in targets if t["type"] == "page"][0]
        self.ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=15)
        self.send("Page.enable")
        self.send("Runtime.enable")

    def send(self, method, params=None):
        self.id += 1
        self.ws.send(json.dumps({"id": self.id, "method": method, "params": params or {}}))
        while True:
            data = json.loads(self.ws.recv())
            if data.get("id") == self.id:
                return data

    def eval(self, script, await_promise=False):
        res = self.send("Runtime.evaluate", {"expression": script, "awaitPromise": await_promise,
                                             "returnByValue": True})
        return (res.get("result") or {}).get("result", {}).get("value")

    def close(self):
        try:
            self.proc.terminate()
        except Exception:  # noqa: BLE001
            pass


LAYOUT_JS = r"""
(function () {
  function rect(el) { if (!el) return null; var r = el.getBoundingClientRect();
    return {x:+r.x.toFixed(2), y:+r.y.toFixed(2), w:+r.width.toFixed(2), h:+r.height.toFixed(2),
            top:+r.top.toFixed(2), bottom:+r.bottom.toFixed(2),
            left:+r.left.toFixed(2), right:+r.right.toFixed(2)}; }
  var meta = document.querySelector('meta[name="viewport"]');
  var composer = document.getElementById('composer');
  var tabbar = document.getElementById('siuTabBar');
  var input = document.getElementById('messageInput');
  return JSON.stringify({
    viewport: meta ? meta.content : null,
    innerWidth: window.innerWidth, innerHeight: window.innerHeight,
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
    hScrollPx: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    composer: rect(composer), tabbar: rect(tabbar),
    inputH: input ? +input.getBoundingClientRect().height.toFixed(2) : null
  });
})();
"""

PAGE_BOTTOM_JS = r"""
(function (viewId) {
  var sec = document.getElementById(viewId);
  if (!sec) return JSON.stringify({error: 'missing ' + viewId});
  var scroller = sec.querySelector('.page-scroll');
  if (scroller) scroller.scrollTop = scroller.scrollHeight;
  var nodes = sec.querySelectorAll('*');
  var SKIP = ['page-scroll', 'page-inner', 'view', 'siu-mod-pane', 'composer-wrap',
              'sidebar', 'chat-scroll', 'siu-mod-tabs', 'panel'];
  var lastVis = null, maxBottom = -Infinity;
  Array.prototype.forEach.call(nodes, function (el) {
    var r = el.getBoundingClientRect();
    var cls = (el.className && el.className.baseVal !== undefined) ? '' : String(el.className || '');
    var skipTag = /^(SECTION|NAV|HEADER|FOOTER|MAIN|FORM|DIV)$/.test(el.tagName) && SKIP.some(function(c){return cls.indexOf(c)>=0;});
    var skipCls = SKIP.some(function(c){return cls.indexOf(c)>=0;});
    if (skipTag || skipCls) return;
    if (r.height > 0 && r.width > 0 && el.offsetParent !== null) {
      if (r.bottom > maxBottom) { maxBottom = r.bottom; lastVis = el; }
    }
  });
  return JSON.stringify({scrollTop: scroller ? scroller.scrollTop : null,
                  lastVisBottom: maxBottom === -Infinity ? null : +maxBottom.toFixed(2),
                  lastVisTag: lastVis ? lastVis.tagName : null,
                  lastVisClass: lastVis ? lastVis.className : null,
                  vh: window.innerHeight});
})("%s")
"""

PROBE_SW = r"""
(function () {
  if (!('serviceWorker' in navigator)) { window.__sw = {supported:false}; return; }
  navigator.serviceWorker.getRegistrations().then(function (regs) {
    var r = regs[0];
    return caches.keys().then(function (keys) {
      return Promise.all(keys.map(function (k) {
        return caches.open(k).then(function (c) {
          return c.keys().then(function (reqs) { return reqs.map(function (x){ return x.url; }); });
        });
      })).then(function (groups) {
        var cached = []; groups.forEach(function (g){ cached = cached.concat(g); });
        window.__sw = {supported:true, regCount: regs.length, active: !!(r && r.active),
          controller: !!navigator.serviceWorker.controller, scope: r ? r.scope : null,
          caches: keys, cachedUrls: cached};
      });
    });
  }).catch(function (e){ window.__sw = {supported:true, error:String(e)}; });
})();
"""


def html_identity():
    def fetch(url):
        with urllib.request.urlopen(url, timeout=15) as r:
            return r.read()
    local = fetch(LOCAL)
    remote = fetch(HTTPS)
    same = hashlib.sha256(local).hexdigest() == hashlib.sha256(remote).hexdigest()
    record("HTML-identity", "本地与 HTTPS 首页 HTML 字节一致（本地几何结论可迁移）",
           f"local={len(local)}B remote={len(remote)}B same={same}", "",
           "PASS" if same else "FAIL")


def run_layout_and_sw():
    cdp = CDP()
    try:
        cdp.connect()
        cdp.send("Page.navigate", {"url": HTTPS})
        time.sleep(6)

        # ---- SW 首次探针（轮询等待注册完成，避免安装竞态）----
        first = None
        for _ in range(10):
            cdp.eval(PROBE_SW)
            time.sleep(1.5)
            first = json.loads(cdp.eval("window.__sw ? JSON.stringify(window.__sw) : null") or "null")
            if first and first.get("regCount") == 1:
                break
        if not first:
            record("SW-https-probe", "HTTPS SW 探针可读取", "", "", "BLOCKED")
        else:
            record("SW-https-count", "HTTPS getRegistrations() 数量为 1",
                   f"regCount={first.get('regCount')}", "",
                   "PASS" if first.get("regCount") == 1 else "FAIL")
            record("SW-https-active", "HTTPS SW active 存在", f"active={first.get('active')}", "",
                   "PASS" if first.get("active") else "FAIL")
            scope = first.get("scope") or ""
            record("SW-https-scope", "HTTPS SW scope 路径为 '/'", f"scope={scope}", "",
                   "PASS" if urlparse(scope).path == "/" else "FAIL")
            cached = first.get("cachedUrls") or []
            api_leak = [u for u in cached if any(u.split("?")[0].endswith(x)
                        for x in ("/push/queue", "/state", "/config", "/chat", "/fs/status",
                                  "/persona/config", "/health"))]
            record("SW-https-api-not-cached", "HTTPS 下 API 响应未写入 SW 缓存", f"leak={api_leak}",
                   f"cached={cached}", "PASS" if not api_leak else "FAIL")

            # reload 后 controller
            cdp.send("Page.reload", {"ignoreCache": False})
            time.sleep(5)
            cdp.eval(PROBE_SW)
            time.sleep(2)
            second = json.loads(cdp.eval("window.__sw ? JSON.stringify(window.__sw) : null") or "null")
            if second is None:
                record("SW-https-controller", "reload 后探针读取成功", "", "", "BLOCKED")
            else:
                record("SW-https-controller", "HTTPS reload 后 controller=true",
                       f"controller={second.get('controller')}", "",
                       "PASS" if second.get("controller") else "FAIL")

            # API 仍走网络：performance 资源条目 transferSize
            perf = cdp.eval("""JSON.stringify(performance.getEntriesByType('resource')
                .filter(function(e){ return /\\/health|\\/push\\/queue/.test(e.name); })
                .map(function(e){ return {name:e.name, transferSize:e.transferSize}; }))""")
            try:
                perf_list = json.loads(perf) if perf else []
            except Exception:  # noqa: BLE001
                perf_list = []
            net_hit = any(x.get("transferSize", 0) > 0 for x in perf_list)
            record("SW-https-api-network", "API 请求仍经网络发起（performance transferSize>0）",
                   json.dumps(perf_list, ensure_ascii=False), "",
                   "PASS" if net_hit else ("BLOCKED" if not perf_list else "FAIL"))
            (EVD / "p4_sw_https_cdp.json").write_text(
                json.dumps({"first": first, "reload": second, "perf": perf_list},
                           ensure_ascii=False, indent=2), encoding="utf-8")

        # ---- 布局几何：两组视口 ----
        for width, height, tag in [(390, 844, "390x844"), (360, 640, "360x640")]:
            cdp.send("Emulation.setDeviceMetricsOverride",
                     {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": True})
            time.sleep(0.8)
            cdp.eval("switchView('chat')")
            time.sleep(0.5)
            lay = json.loads(cdp.eval(LAYOUT_JS) or "null")
            if not lay:
                record(f"LAY-{tag}-probe", f"{width}x{height} 几何探针可读取", "", "", "BLOCKED")
                continue
            vf = "viewport-fit=cover" in (lay.get("viewport") or "")
            record(f"LAY-{tag}-viewportfit", f"{width}x{height} meta 含 viewport-fit=cover",
                   f"viewport={lay.get('viewport')}", "", "PASS" if vf else "FAIL")
            record(f"LAY-{tag}-hscroll", f"{width}x{height} 无横向滚动",
                   f"scrollWidth={lay.get('scrollWidth')} clientWidth={lay.get('clientWidth')} "
                   f"hScrollPx={lay.get('hScrollPx')}", "",
                   "PASS" if (lay.get("hScrollPx") or 0) <= 1 else "FAIL")
            composer, tabbar = lay.get("composer"), lay.get("tabbar")
            if composer and tabbar:
                overlap = not (composer["bottom"] <= tabbar["top"] + 0.5
                               or tabbar["bottom"] <= composer["top"] - 0.5)
                record(f"LAY-{tag}-no-overlap", "composer 与 .siu-tabbar 不相交",
                       f"composer={composer} tabbar={tabbar} overlap={overlap}", "",
                       "PASS" if not overlap else "FAIL")
            else:
                record(f"LAY-{tag}-no-overlap", "composer/tabbar 存在", "", "", "BLOCKED")
            ih = lay.get("inputH")
            record(f"LAY-{tag}-input-h", "输入框高度 ≥36px", f"inputH={ih}", "",
                   "PASS" if ih is not None and ih >= 36 else "FAIL")
            for view_id, name in [("view-work", "Work"), ("view-life", "Life")]:
                cdp.eval(f"switchView('{view_id.split('-')[1]}')")
                time.sleep(0.8)
                bottom = json.loads(cdp.eval(PAGE_BOTTOM_JS % view_id) or "null")
                if not bottom:
                    record(f"LAY-{tag}-{name}-bottom", f"{name} 页底部内容可见", "探针失败", "", "BLOCKED")
                    continue
                tabbar_top = (lay.get("tabbar") or {}).get("top", lay["innerHeight"])
                last_bottom = bottom.get("lastVisBottom")
                visible = last_bottom is not None and last_bottom <= tabbar_top + 1.0
                record(f"LAY-{tag}-{name}-bottom", f"{name} 页滚到底最后一块可见内容不被 tabbar 遮住",
                       json.dumps(bottom, ensure_ascii=False), "", "PASS" if visible else "FAIL")
            (EVD / f"p5_layout_{tag}.json").write_text(
                json.dumps({"size": [width, height], "layout": lay}, ensure_ascii=False, indent=2),
                encoding="utf-8")
    finally:
        cdp.close()


def main():
    html_identity()
    try:
        run_layout_and_sw()
    except Exception as e:  # noqa: BLE001
        record("CDP", "Chrome headless CDP 可用", f"err={e!r}", "", "BLOCKED")

    summary = {"ts": datetime.now().isoformat(), "results": RESULTS}
    (EVD / "pwa_layout_result.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    fails = [r for r in RESULTS if r["verdict"] == "FAIL"]
    blocked = [r for r in RESULTS if r["verdict"] == "BLOCKED"]
    print(f"\n===== 汇总: {len(RESULTS)} 项 | FAIL={len(fails)} BLOCKED={len(blocked)} =====", flush=True)
    for r in RESULTS:
        print(f"{r['case']}: {r['verdict']}", flush=True)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
