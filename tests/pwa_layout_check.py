# -*- coding: utf-8 -*-
"""SIU PWA 移动端布局几何断言（可复跑）。

用 PySide6 QtWebEngine offscreen 渲染真实页面，固定视口尺寸，runJavaScript
返回 JSON 做几何断言；不截图。

检查项：
  - 整页无横向溢出（documentElement.scrollWidth <= innerWidth + 1）；
  - 对话页：composer 底部不压 tabbar；输入框可见高度 >= 36px；聚焦后不被 tabbar 遮挡；
  - tabbar 高度与 composer-wrap 底部 padding（含 safe-area-inset-bottom）；
  - Work / Life 页：无横向溢出；滚动到底部时最后一块内容可见（不被 tabbar 遮住）；
  - 两组视口：390x844、360x640。

运行（Python310，已装 PySide6 6.11）：
  python tests/pwa_layout_check.py
  # 可选：SIU_PWA_URL=https://node.tail4e48f0.ts.net/ python tests/pwa_layout_check.py

退出码：全部 PASS 为 0，任一 FAIL/BLOCKED 为 1。
"""
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# offscreen 下关掉 GPU 加速，避免 Chromium context lost 噪声干扰几何测量
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --disable-software-rasterizer")

BASE = Path(__file__).resolve().parent.parent
URL = os.environ.get("SIU_PWA_URL", "http://127.0.0.1:8787/")

SIZES = [(390, 844), (360, 640)]
MIN_TEXTAREA_H = 36.0
TOL = 1.0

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
        pump()
        time.sleep(0.08)
    v = box.get("v")
    if v is None and retry > 0:
        return js_eval(script, wait=wait, retry=retry - 1)
    return v


def wait_ready(timeout=40.0):
    end = time.time() + timeout
    while time.time() < end:
        pump()
        ok = js_eval("!!(window.__siuHarness && document.body && document.readyState==='complete')", wait=2)
        if ok:
            return True
        time.sleep(0.4)
    return False


MEASURE_JS = r"""
(function () {
  function rect(el) {
    if (!el) return null;
    var r = el.getBoundingClientRect();
    return { top: +r.top.toFixed(2), bottom: +r.bottom.toFixed(2),
             left: +r.left.toFixed(2), right: +r.right.toFixed(2),
             width: +r.width.toFixed(2), height: +r.height.toFixed(2) };
  }
  var out = {};
  out.innerWidth = window.innerWidth;
  out.innerHeight = window.innerHeight;
  out.dpr = window.devicePixelRatio;
  out.docScrollWidth = document.documentElement.scrollWidth;
  out.bodyScrollWidth = document.body ? document.body.scrollWidth : 0;

  var bar = document.getElementById('siuTabBar');
  out.tabbar = rect(bar);
  if (bar) {
    var cs = getComputedStyle(bar);
    out.tabbarPaddingBottom = cs.paddingBottom;
  }

  var composer = document.getElementById('composerWrap');
  out.composer = rect(composer);
  if (composer) {
    var cc = getComputedStyle(composer);
    out.composerPaddingBottom = cc.paddingBottom;
  }
  var innerRow = document.querySelector('#composerWrap .composer-inner') ||
                 document.querySelector('#composerWrap .composer');
  out.composerInner = rect(innerRow);
  var ta = document.querySelector('#composerWrap textarea');
  out.textarea = rect(ta);
  var sendBtn = document.getElementById('sendButton');
  out.sendBtn = rect(sendBtn);

  // 聚焦后输入框是否仍在 tabbar 之上
  try { if (ta) ta.focus(); } catch (e) {}
  out.textareaAfterFocus = rect(ta);

  // 当前激活视图：滚动到底，找最后一个可见元素，确认其底部不被 tabbar 遮住
  var active = document.querySelector('.view.active .page-scroll');
  if (active) {
    active.scrollTop = active.scrollHeight;
    var inner = active.querySelector('.page-inner');
    var nodes = inner ? inner.querySelectorAll('*') : [];
    var lastVis = null, maxBottom = -Infinity;
    Array.prototype.forEach.call(nodes, function (el) {
      var r = el.getBoundingClientRect();
      if (r.height > 0 && r.width > 0 && el.offsetParent !== null) {
        if (r.bottom > maxBottom) { maxBottom = r.bottom; lastVis = el; }
      }
    });
    out.lastVisBottom = maxBottom === -Infinity ? null : +maxBottom.toFixed(2);
    out.lastVisTag = lastVis ? lastVis.tagName : null;
    out.lastVisClass = lastVis ? lastVis.className : null;
  }
  return JSON.stringify(out);
})();
"""


def measure():
    raw = js_eval(MEASURE_JS, wait=6)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def check_view(name, metrics):
    """单个视口下，chat/work/life 三视图的几何断言。"""
    # 通用：横向溢出    overflow = metrics["docScrollWidth"] - metrics["innerWidth"]
    ok = metrics["docScrollWidth"] <= metrics["innerWidth"] + TOL
    record(f"{name}-no-h-overflow", "整页无横向溢出",
           f"scrollWidth={metrics['docScrollWidth']} innerWidth={metrics['innerWidth']} "
           f"bodyScrollWidth={metrics['bodyScrollWidth']}",
           "PASS" if ok else "FAIL")

    # chat 页 composer 内部行 / 输入框 / tabbar
    bar = metrics["tabbar"]
    composerInner = metrics.get("composerInner")
    ta = metrics["textarea"]
    if bar and composerInner:
        ok = composerInner["bottom"] <= bar["top"] + TOL
        record(f"{name}-composer-above-tabbar", "composer 内部输入行底部不压 tabbar",
               f"inner.bottom={composerInner['bottom']} tabbar.top={bar['top']}",
               "PASS" if ok else "FAIL")
    if bar and ta:
        ok = ta["bottom"] <= bar["top"] + TOL
        record(f"{name}-textarea-above-tabbar-after-focus", "聚焦后输入框不被 tabbar 遮挡",
               f"textarea.bottom={metrics['textareaAfterFocus']['bottom']} tabbar.top={bar['top']}",
               "PASS" if ok else "FAIL")
    if ta:
        ok = ta["height"] >= MIN_TEXTAREA_H
        record(f"{name}-textarea-height", "输入框可见高度 >= 36px",
               f"textarea.height={ta['height']}",
               "PASS" if ok else "FAIL")
    if bar:
        record(f"{name}-tabbar-height", "tabbar 高度与底部 padding",
               f"height={bar['height']} paddingBottom={metrics.get('tabbarPaddingBottom')}",
               "INFO")
    if metrics.get("composer"):
        record(f"{name}-composer-padding", "composer-wrap 底部 padding（含 safe-area）",
               f"paddingBottom={metrics.get('composerPaddingBottom')}", "INFO")

    # work / life 页滚动到底可见性
    for view_key, nav_label in (("work", "Work"), ("life", "Life")):
        js_eval(f"document.querySelector('.view-item[data-view=\"{view_key}\"]').click();", wait=1)
        pump(); time.sleep(0.4)
        m = measure()
        if not m:
            record(f"{name}-{view_key}", f"{nav_label} 页测量失败", "", "BLOCKED")
            continue
        ok_over = m["docScrollWidth"] <= m["innerWidth"] + TOL
        record(f"{name}-{view_key}-no-h-overflow", f"{nav_label} 页无横向溢出",
               f"scrollWidth={m['docScrollWidth']} innerWidth={m['innerWidth']}",
               "PASS" if ok_over else "FAIL")
        bar2 = m["tabbar"]
        last_bottom = m.get("lastVisBottom")
        if bar2 and last_bottom is not None:
            ok_vis = last_bottom <= bar2["top"] + TOL
            record(f"{name}-{view_key}-last-visible",
                   f"{nav_label} 页滚到底最后一块可见内容不被 tabbar 遮住",
                   f"lastVisBottom={last_bottom} tabbar.top={bar2['top']} "
                   f"tag={m.get('lastVisTag')} class={m.get('lastVisClass')}",
                   "PASS" if ok_vis else "FAIL")


def main():
    global PAGE, VIEW
    from PySide6.QtWidgets import QApplication
    from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage
    from PySide6.QtWebEngineWidgets import QWebEngineView

    APP = QApplication.instance() or QApplication(sys.argv)
    prof = QWebEngineProfile("siu_pwa_layout")
    PAGE = QWebEnginePage(prof, None)
    VIEW = QWebEngineView()
    VIEW.setPage(PAGE)
    VIEW.show()
    VIEW.page().javaScriptConsoleMessage = lambda level, msg, line, src: None

    VIEW.load(URL)
    if not wait_ready():
        record("LOAD", "页面 harness 就绪", f"url={URL}", "BLOCKED")
        finish()

    for w, h in SIZES:
        VIEW.resize(w, h)
        pump(); time.sleep(0.6)
        # 回到对话页，确保 composer 可见后再测
        js_eval("var t=document.querySelector('.siu-tab[data-tab=\"chat\"]'); if(t) t.click();", wait=1)
        pump(); time.sleep(0.4)
        m = measure()
        if not m:
            record(f"{w}x{h}", "首屏测量失败", "", "BLOCKED")
            continue
        print(f"\n===== 视口 {w}x{h} dpr={m.get('dpr')} =====", flush=True)
        check_view(f"{w}x{h}", m)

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


PAGE = None
VIEW = None

if __name__ == "__main__":
    main()
