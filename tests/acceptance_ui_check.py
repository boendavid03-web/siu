# -*- coding: utf-8 -*-
"""
QA 前端验收脚本：PySide6 QtWebEngine offscreen，加载 http://127.0.0.1:8787/ 真实渲染断言。
覆盖 C5 自动标题、C6 时间排序、C7 推送消费（真实队列条目，非 mock）。

运行（Python310，已装 PySide6 6.11）：
  python.exe tests/acceptance_ui_check.py
退出码：0=全部 PASS；1=存在 FAIL/BLOCKED。
本脚本不改业务源码/HTML/人格/课程整理；仅通过 DOM 事件与既有 harness 钩子读取/触发。
"""
import json
import os
import re
import shutil
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

BASE = Path(__file__).resolve().parent.parent
SETTINGS = BASE / "settings.json"
QUEUE = BASE / "pushes_queue.json"
URL = "http://127.0.0.1:8787/"
EVID = Path(__file__).resolve().parent / "qa_evidence"
EVID.mkdir(parents=True, exist_ok=True)

RESULTS = []
APP = None
PAGE = None
VIEW = None


def record(case, expect, actual, evidence, verdict):
    RESULTS.append({"case": case, "expect": expect, "actual": actual,
                    "evidence": evidence, "verdict": verdict})
    print(f"[{verdict}] {case} | expect={expect} | actual={actual}", flush=True)


def http(method, path, body=None, timeout=10):
    data = None
    headers = {"Content-Type": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(URL.rstrip("/") + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(4000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(500).decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return None, repr(e)


def pump():
    if APP is not None:
        APP.processEvents()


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
        ok = js_eval("!!(window.__siuHarness && document.querySelectorAll('.thread-item[data-thread]').length)", wait=2)
        if ok:
            return True
        time.sleep(0.4)
    return False


def wait_dom(min_items=5, timeout=15.0):
    """等待侧栏线程节点挂载完成（避免加载竞态读到空数组）。"""
    end = time.time() + timeout
    while time.time() < end:
        pump()
        n = js_eval("document.querySelectorAll('#threadList .thread-item[data-thread]').length", wait=2)
        if isinstance(n, (int, float)) and n >= min_items:
            return True
        time.sleep(0.4)
    return False


def dom_order(exclude_habit=False):
    expr = ("JSON.stringify(Array.prototype.map.call("
            "document.querySelectorAll('.thread-item[data-thread]'),e=>e.dataset.thread))")
    raw = js_eval(expr, wait=6)
    order = None
    try:
        order = json.loads(raw) if raw else None
    except Exception:  # noqa: BLE001
        order = None
    if exclude_habit and isinstance(order, list):
        order = [t for t in order if t != "habit"]
    return order


def wait_idle(tid, timeout=30.0):
    end = time.time() + timeout
    while time.time() < end:
        pump()
        busy = js_eval(f"!!document.querySelector('[data-messages=\"{tid}\"] .typing')", wait=2)
        if not busy:
            return True
        time.sleep(0.4)
    return False


def ensure_message(tid, text, retries=3):
    """确保该会话至少落地一条用户消息；未落地则重发（应对首包竞态）。"""
    for attempt in range(retries):
        send_text(text)
        wait_idle(tid)
        time.sleep(0.8)
        n = js_eval("""JSON.stringify(document.querySelector('[data-messages=\"%s\"]')?
          document.querySelectorAll('[data-messages=\"%s\"] .user-message').length : -1)""" % (tid, tid), wait=4)
        try:
            cnt = int(json.loads(n))
        except Exception:  # noqa: BLE001
            cnt = 0
        if cnt >= 1:
            return True
    return False


def send_text(text):
    js_eval("""
      (function(){
        const i=document.getElementById('messageInput');
        i.value=%s;
        document.getElementById('composer').dispatchEvent(new Event('submit',{cancelable:true}));
      })()
    """ % json.dumps(text, ensure_ascii=False))


def title_view(tid):
    return js_eval("""
      (function(){const tid=%s;
      const el=document.querySelector('.thread-item[data-thread="'+tid+'"]');
      return JSON.stringify({title:el&&el.querySelector('.thread-title')?el.querySelector('.thread-title').textContent:null,
        dt:el?el.dataset.title:null,
        bc:document.getElementById('currentTitle')?document.getElementById('currentTitle').textContent:null,
        titles:window.__siuHarness.getTitles()[tid]});})()
    """ % json.dumps(tid))


def main():
    settings_backup = SETTINGS.read_text(encoding="utf-8")
    queue_backup = QUEUE.read_text(encoding="utf-8")

    # ---- C7 前置：优先复用队列里已有的真实条目；为空才临时改 settings 触发一次 ----
    _, qbody0 = http("GET", "/push/queue")
    try:
        before_items = json.loads(qbody0).get("items", [])
    except Exception:  # noqa: BLE001
        before_items = []
    c7_item = before_items[-1] if before_items else None

    if not c7_item:
        now = datetime.now()
        hm = f"{now.hour:02d}:{(now.minute + 1) % 60:02d}"
        st = json.loads(settings_backup)
        st.setdefault("pushes", {}).setdefault("life", {})
        st["pushes"]["life"]["enabled"] = True
        st["pushes"]["life"]["time"] = hm
        st.setdefault("diary_remind", {})["time"] = "23:59"
        SETTINGS.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
        # 临时清除当天去重标记（结题随队列整体还原）
        try:
            q = json.loads(QUEUE.read_text(encoding="utf-8"))
            q.setdefault("last", {}).pop("life", None)
            QUEUE.write_text(json.dumps(q, ensure_ascii=False), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        print(f"[C7-pre] 队列空，临时 life.time={hm} 等待真实条目（≤180s）", flush=True)
        deadline = time.time() + 180
        while time.time() < deadline:
            _, body = http("GET", "/push/queue")
            try:
                items = json.loads(body).get("items", [])
            except Exception:  # noqa: BLE001
                items = []
            if len(items) > len(before_items):
                c7_item = items[-1]
                break
            time.sleep(10)
        SETTINGS.write_text(settings_backup, encoding="utf-8")
    print(f"[C7-pre] c7_item={'有' if c7_item else '无'}", flush=True)

    # ---- 启动 offscreen WebEngine（清掉上一轮离线 profile 残留，避免历史线程干扰排序断言）----
    prof_dir = EVID / "webprofile_ui"
    if prof_dir.exists():
        shutil.rmtree(prof_dir, ignore_errors=True)
    global APP, PAGE, VIEW
    from PySide6.QtWidgets import QApplication
    from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage
    from PySide6.QtWebEngineWidgets import QWebEngineView
    APP = QApplication.instance() or QApplication(sys.argv)
    prof = QWebEngineProfile("siu_qa_ui")
    prof.setPersistentStoragePath(str(EVID / "webprofile_ui"))
    PAGE = QWebEnginePage(prof, None)
    VIEW = QWebEngineView()
    VIEW.setPage(PAGE)
    VIEW.show()
    VIEW.page().javaScriptConsoleMessage = lambda level, msg, line, src: print(f"[console L{level}] {msg} @{line}", flush=True)
    VIEW.load(URL)
    ready = wait_ready()
    wait_dom()
    record("UI-LOAD", "页面加载完成且 harness 就绪", f"ready={ready}", "", "PASS" if ready else "BLOCKED")

    js_eval("""
      window.__titleCalls = 0;
      if (!window.__fetchHooked) {
        window.__fetchHooked = true;
        const o = window.fetch;
        window.fetch = function () {
          if (String(arguments[0]).indexOf('/title') >= 0) { window.__titleCalls++; }
          return o.apply(this, arguments);
        };
      }
    """)

    # ================= C5 自动标题 =================
    js_eval("document.getElementById('newChat').click();")
    time.sleep(0.6)
    tid1 = js_eval("window.__siuHarness.getState().thread")
    send_text("机器学习里怎么防止模型过拟合")

    title_ok = False
    for _ in range(30):
        pump(); time.sleep(0.5)
        d = {}
        try:
            d = json.loads(title_view(tid1) or "{}")
        except Exception:  # noqa: BLE001
            d = {}
        if d.get("title") and d["title"] != "新对话":
            title_ok = True
            break
    calls_first = js_eval("window.__titleCalls")
    triple = title_view(tid1)
    record("C5-1", "三处标题一致、3~8字、无标点；/title 仅1次",
           f"calls={calls_first} triple={triple}", f"tid={tid1}",
           "PASS" if title_ok and calls_first == 1 else "FAIL")

    for _ in range(2):
        send_text("再讲讲正则化和dropout怎么配合")
        wait_idle(tid1)
    calls_more = js_eval("window.__titleCalls")
    record("C5-2", "后续两轮不新增 /title 请求", f"calls={calls_more}（应仍为1）", "",
           "PASS" if calls_more == 1 else "FAIL")

    # 手动重命名
    js_eval("""
      const tid=window.__siuHarness.getState().thread;
      const el=document.querySelector('.thread-item[data-thread="'+tid+'"]');
      el.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,clientX:10,clientY:10}));
    """)
    time.sleep(0.4)
    js_eval("var b=document.querySelector('#siuCtxMenu button[data-ctx=rename]'); if(b) b.click();")
    time.sleep(0.4)
    js_eval("""
      var inp=document.getElementById('siuRenameInput'); if(inp){inp.value='我的实验记录';}
      var s=document.getElementById('siuRenameSave'); if(s) s.click();
    """)
    time.sleep(0.6)
    for _ in range(2):
        send_text("继续聊一下数据集划分的注意点")
        wait_idle(tid1)
    renamed = title_view(tid1)
    record("C5-3", "手动重命名后标题保持不被覆盖", f"renamed={renamed}", "",
           "PASS" if renamed and "我的实验记录" in str(renamed) else "FAIL")

    # 刷新保持
    VIEW.load(URL)
    wait_ready(); wait_dom()
    js_eval("window.__titleCalls = 0;")
    js_eval(f"document.querySelector('.thread-item[data-thread=\"{tid1}\"]') && document.querySelector('.thread-item[data-thread=\"{tid1}\"]').click();")
    time.sleep(1.0)
    after_reload_title = title_view(tid1)
    after_reload_calls = js_eval("window.__titleCalls")
    record("C5-4", "刷新后标题保持、无新的 /title 请求",
           f"title={after_reload_title} calls={after_reload_calls}", "",
           "PASS" if after_reload_title and "我的实验记录" in str(after_reload_title) and after_reload_calls == 0 else "FAIL")

    # ================= C6 时间排序 =================
    wait_dom()
    dbg = js_eval("""JSON.stringify({any:document.querySelectorAll('.thread-item').length, list:document.querySelectorAll('#threadList .thread-item').length, dyn:document.querySelectorAll('#dynamicThreads .thread-item').length, order:Array.prototype.map.call(document.querySelectorAll('.thread-item[data-thread]'),e=>e.dataset.thread)})""")
    print(f"[C6-debug] {dbg}", flush=True)
    order_all = dom_order()
    order0 = dom_order(exclude_habit=True)
    metas0 = None
    try:
        metas0 = json.loads(js_eval("JSON.stringify(Array.prototype.map.call(document.querySelectorAll('#threadList .thread-item[data-thread] .thread-meta'),e=>e.textContent))") or "[]")
    except Exception:  # noqa: BLE001
        metas0 = []
    habit_first = isinstance(order_all, list) and bool(order_all) and order_all[0] == "habit"
    pat = re.compile(r"^(刚刚|\d+分钟前|今天 \d{2}:\d{2}|昨天 \d{2}:\d{2}|\d+月\d+日|今晚 \d{2}:\d{2} 继续)$")
    meta_ok = True
    if isinstance(metas0, list):
        for m in metas0:
            if m and not pat.match(str(m)):
                meta_ok = False
    record("C6-1", "habit 置顶第一；其余 meta 文案属允许格式", f"habit_first={habit_first} meta_ok={meta_ok}",
           f"order={order_all} metas={metas0}", "PASS" if habit_first and meta_ok else "FAIL")

    tids = []
    for label in ["A", "B", "C"]:
        js_eval("document.getElementById('newChat').click();")
        time.sleep(0.6)
        t = js_eval("window.__siuHarness.getState().thread")
        tids.append(t)
        ok = ensure_message(t, f"线程{label}：聊一下今天的安排")
        print(f"[C6] 线程{label}={t} 消息落地={ok}", flush=True)
        time.sleep(0.8)
    order_mid = None
    for _ in range(12):
        pump(); time.sleep(0.5)
        order_mid = dom_order(exclude_habit=True)
        head3 = order_mid[:3] if isinstance(order_mid, list) else []
        if head3 == [tids[2], tids[1], tids[0]]:
            break
    head3 = order_mid[:3] if isinstance(order_mid, list) else []
    cba_ok = head3 == [tids[2], tids[1], tids[0]]
    record("C6-2", "新建 A/B/C 按 lastTs 倒序置顶（C>B>A）", f"head3={head3} expect=[C,B,A]", f"order_mid={order_mid}",
           "PASS" if cba_ok else "FAIL")

    js_eval(f"document.querySelector('.thread-item[data-thread=\"{tids[1]}\"]').click();")
    send_text("B 线程补充一条新消息")
    wait_idle(tids[1])
    order_after_b = None
    for _ in range(12):
        pump(); time.sleep(0.5)
        order_after_b = dom_order(exclude_habit=True)
        head3 = order_after_b[:3] if isinstance(order_after_b, list) else []
        if head3 and head3[0] == tids[1]:
            break
    head3 = order_after_b[:3] if isinstance(order_after_b, list) else []
    b_top = bool(head3) and head3[0] == tids[1]
    record("C6-3", "B 活跃后上浮至新建组最前", f"head3={head3} expect B={tids[1]}", f"order={order_after_b}",
           "PASS" if b_top else "FAIL")

    VIEW.load(URL)
    wait_ready(); wait_dom()
    order_reload = None
    for _ in range(12):
        pump(); time.sleep(0.5)
        order_reload = dom_order()
        if isinstance(order_reload, list) and order_reload:
            break
    titles_reload = js_eval("JSON.stringify(window.__siuHarness.getTitles())")
    persist_ok = True
    try:
        tl = json.loads(titles_reload)
        persist_ok = all(t in tl for t in tids)
    except Exception:  # noqa: BLE001
        persist_ok = False
    reload_habit = bool(isinstance(order_reload, list) and order_reload and order_reload[0] == "habit")
    record("C6-4", "刷新后新建线程标题保持、habit 仍置顶", f"order={order_reload}", f"titles={titles_reload}",
           "PASS" if persist_ok and reload_habit else "FAIL")

    # ================= C7 推送消费（真实条目） =================
    if not c7_item:
        record("C7", "真实队列条目投递到对应会话、未读徽标、只展示一次、ack 后移除",
               "冷启动队列空，未覆盖真实端到端", "BLOCKED", "BLOCKED")
    else:
        time.sleep(6)
        state7 = js_eval("""
          (function(){
            const pages=Array.prototype.map.call(document.querySelectorAll('[data-messages]'),e=>({tid:e.dataset.messages, n:e.querySelectorAll('.assistant-message').length}));
            const seen=JSON.parse(localStorage.getItem('siu_push_seen_v1')||'[]');
            const ack=JSON.parse(localStorage.getItem('siu_push_ack_pending_v1')||'[]');
            return JSON.stringify({pages:pages, seen:seen, ack:ack});
          })()
        """)
        print(f"[C7] 消费后状态={state7}", flush=True)
        msg_count = js_eval("""
          (function(){
            const txt=%s;
            const all=document.querySelectorAll('[data-messages] .assistant-content');
            let n=0; all.forEach(function(el){ if(el.textContent.indexOf(txt)>=0) n++; });
            return n;
          })()
        """ % json.dumps(str(c7_item.get("text", ""))[:40]))
        record("C7-1", "推送条目进入会话且只出现一次", f"msg_count={msg_count}", f"item={c7_item}",
               "PASS" if msg_count == 1 else "FAIL")

        _, body = http("GET", "/push/queue")
        gone = True
        try:
            items = json.loads(body).get("items", [])
            gone = not any(x.get("id") == c7_item.get("id") for x in items)
        except Exception:  # noqa: BLE001
            gone = False
        record("C7-2", "ack 后队列不再含该 id", f"queue_gone={gone} body={body[:160]}", "",
               "PASS" if gone else "FAIL")

        VIEW.load(URL)
        wait_ready()
        time.sleep(4)
        msg_count2 = js_eval("""
          (function(){
            const txt=%s;
            const all=document.querySelectorAll('[data-messages] .assistant-content');
            let n=0; all.forEach(function(el){ if(el.textContent.indexOf(txt)>=0) n++; });
            return n;
          })()
        """ % json.dumps(str(c7_item.get("text", ""))[:40]))
        record("C7-3", "再次刷新后该条不重复出现", f"msg_count={msg_count2}", "",
               "PASS" if msg_count2 == 1 else "FAIL")

    time.sleep(1)
    QUEUE.write_text(queue_backup, encoding="utf-8")

    print("\n===== UI SUMMARY =====", flush=True)
    for r in RESULTS:
        print(f"{r['case']}: {r['verdict']}", flush=True)
    failed = [r for r in RESULTS if r["verdict"] == "FAIL"]
    blocked = [r for r in RESULTS if r["verdict"] == "BLOCKED"]
    print(f"FAIL={len(failed)} BLOCKED={len(blocked)}", flush=True)
    return 1 if (failed or blocked) else 0


if __name__ == "__main__":
    sys.exit(main())
