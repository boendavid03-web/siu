# -*- coding: utf-8 -*-
"""SIU PWA Service Worker / 缓存联调探针（可复跑）。

检查：
  - getRegistrations() 数量为 1；
  - active 存在；reload 后 controller 为 true；scope === '/'；
  - API 路径（/push/queue、/state、/config 等）不被 SW 写入缓存；
  - 首页 / 与图标被壳缓存（install 预缓存生效）。

退出码：通过 0，未通过 1。
用法：
  python tests/pwa_sw_check.py
  SIU_PWA_URL=https://node.tail4e48f0.ts.net/ python tests/pwa_sw_check.py
"""
import json
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --disable-software-rasterizer")

URL = os.environ.get("SIU_PWA_URL", "http://127.0.0.1:8787/")
PAGE = None
VIEW = None
RESULTS = []


def record(check, desc, numbers, status):
    RESULTS.append({"check": check, "desc": desc, "numbers": numbers, "status": status})
    print(f"[{status}] {check} | {desc} | {numbers}", flush=True)


def pump():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app:
        app.processEvents()


def js_eval(script, wait=5.0, retry=2):
    box = {}
    PAGE.runJavaScript(script, 0, lambda v: box.update(v=v))
    end = time.time() + wait
    while "v" not in box and time.time() < end:
        pump(); time.sleep(0.08)
    v = box.get("v")
    if v is None and retry > 0:
        return js_eval(script, wait=wait, retry=retry - 1)
    return v


PROBE_JS = r"""
(function () {
  if (!('serviceWorker' in navigator)) {
    window.__swProbe = { supported: false };
    return;
  }
  navigator.serviceWorker.getRegistrations().then(function (regs) {
    var r = regs[0];
    return caches.keys().then(function (keys) {
      return Promise.all(keys.map(function (k) {
        return caches.open(k).then(function (c) {
          return c.keys().then(function (reqs) {
            return reqs.map(function (x) { return x.url; });
          });
        });
      })).then(function (groups) {
        var cached = [];
        groups.forEach(function (g) { cached = cached.concat(g); });
        window.__swProbe = {
          supported: true,
          regCount: regs.length,
          active: !!(r && r.active),
          controller: !!navigator.serviceWorker.controller,
          scope: r ? r.scope : null,
          caches: keys,
          cachedUrls: cached
        };
      });
    });
  }).catch(function (err) {
    window.__swProbe = { supported: true, error: String(err) };
  });
})();
"""


def read_probe(wait=8.0):
    end = time.time() + wait
    while time.time() < end:
        pump(); time.sleep(0.2)
        v = js_eval("window.__swProbe ? JSON.stringify(window.__swProbe) : null", wait=2)
        if v:
            try:
                return json.loads(v)
            except Exception:
                return None
    return None


def main():
    from PySide6.QtWidgets import QApplication
    from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage
    from PySide6.QtWebEngineWidgets import QWebEngineView

    global PAGE, VIEW
    APP = QApplication.instance() or QApplication(sys.argv)
    prof = QWebEngineProfile("siu_pwa_sw")
    PAGE = QWebEnginePage(prof, None)
    VIEW = QWebEngineView()
    VIEW.setPage(PAGE)
    VIEW.show()
    VIEW.page().javaScriptConsoleMessage = lambda level, msg, line, src: None

    VIEW.load(URL)
    # 等页面与 SW 安装
    end = time.time() + 20
    while time.time() < end:
        pump(); time.sleep(0.4)
        if js_eval("document.readyState === 'complete' && !!window.__siuHarness", wait=2):
            break

    time.sleep(3)
    js_eval(PROBE_JS)
    probe = read_probe()

    if not probe:
        record("sw-probe", "未能读取 SW 探针结果", "", "BLOCKED")
        finish()

    if not probe.get("supported"):
        record("sw-supported", "当前运行环境不支持 serviceWorker", "", "BLOCKED")
        finish()

    record("sw-count", "getRegistrations() 数量为 1", f"regCount={probe.get('regCount')}",
           "PASS" if probe.get("regCount") == 1 else "FAIL")
    record("sw-active", "SW active 存在", f"active={probe.get('active')}",
           "PASS" if probe.get("active") else "FAIL")
    from urllib.parse import urlparse
    record("sw-scope", "SW scope 路径为 '/'",
           f"scope={probe.get('scope')} path={urlparse(probe.get('scope') or '').path}",
           "PASS" if urlparse(probe.get("scope") or "").path == "/" else "FAIL")

    cached = probe.get("cachedUrls") or []
    api_leak = [u for u in cached if any(
        u.split("?")[0].endswith(p) for p in
        ("/push/queue", "/state", "/config", "/chat", "/fs/status", "/persona/config"))]
    record("sw-api-not-cached", "API 响应未被写入 SW 缓存", f"leak={api_leak}",
           "PASS" if not api_leak else "FAIL")

    shell = [u for u in cached if u.endswith(("/", "/icons/icon-192.png", "/manifest.webmanifest"))]
    record("sw-shell-cached", "app shell（首页/图标/manifest）已入缓存",
           f"shell={len(shell)}", "PASS" if len(shell) >= 1 else "FAIL")

    # reload 后 controller 应为 true
    VIEW.load(URL)
    time.sleep(2)
    js_eval(PROBE_JS)
    probe2 = read_probe()
    if probe2 is None:
        record("sw-controller-reload", "reload 后探针读取失败", "", "BLOCKED")
    else:
        record("sw-controller-reload", "reload 后页面被 SW 控制（controller=true）",
               f"controller={probe2.get('controller')}",
               "PASS" if probe2.get("controller") else "FAIL")

    finish()


def finish():
    fails = [r for r in RESULTS if r["status"] in ("FAIL", "BLOCKED")]
    print("\n===== 汇总 =====", flush=True)
    print(f"总检查 {len(RESULTS)} 项，FAIL/BLOCKED {len(fails)} 项", flush=True)
    if fails:
        for r in fails:
            print(f"  未通过: {r['check']} | {r['desc']} | {r['numbers']}", flush=True)
        sys.exit(1)
    print("ALL PASS", flush=True)
    sys.exit(0)


if __name__ == "__main__":
    main()
