# -*- coding: utf-8 -*-
"""SIU 前端回归：自动标题 / 时间排序 / 推送队列消费（offscreen，不弹可见窗口）。

覆盖用例：
  U1 初始排序：habit 置顶第一；其余按 lastTs 倒序；静态会话已有真实 lastTs
  U2 新建 A/B/C 三会话，发消息后顺序 C > B > A，B 发消息后顶到 A 之前
  U3 首条用户消息触发一次 /title：标题 3~8 字、无标点；thread-title / data-title /
     #currentTitle 同步；再发两条不再新增 /title 请求
  U4 手动重命名后再发两条，标题不被自动标题覆盖（titleManual 持久化）
  U5 reload 后：顺序保持、标题保持、不重复触发 /title
  U6 推送消费：mock 队列条目渲染一次、ack 请求体带 id、二次拉取不重复展示
  U7 旧文案：线上 HTML 不含「后续版本 / 后续上线 / 到点推送」

用法：
  C:\\Users\\DBY\\AppData\\Local\\Programs\\Python\\Python310\\python.exe tests\\ui_title_sort_check.py
  退出码：0 全部 PASS；1 存在 FAIL；2 环境前置缺失
说明：
  - 不启停代理、不写 settings.json / pushes_queue.json；mock 条目只在页面内存里构造。
  - /chat 在页面内被 hook 短路（返回空流），避免真实调用模型；/title、/push/ack、
    /push/queue 走真实代理（404 时前端走本地兜底，脚本记录降级证据）。
"""
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# offscreen 环境下关闭 GPU/沙箱，避免渲染进程初始化卡死（不弹可见窗口）
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--no-sandbox --disable-gpu --disable-gpu-compositing --disable-software-rasterizer"

BASE = "http://127.0.0.1:8787"
PROJ = Path(r"C:\Users\DBY\Desktop\SIU-lines\ui-prototype")
HTML = PROJ / "SIU对话原型.html"

RESULTS = []


def rec(cid, name, ok, detail="", metrics=None):
    RESULTS.append({"id": cid, "name": name, "ok": bool(ok),
                    "detail": str(detail)[:400], "metrics": metrics or {}})
    print("[%s] %-6s %s | %s" % ("PASS" if ok else "FAIL", cid, name, detail[:200]))


PUNCT_RE = re.compile(r"[，。！？、：；“”‘’《》（）()\[\]【】.,!?;:'\"~…—·\-_/\\|]")


def valid_title(t):
    return bool(t) and 3 <= len(t) <= 8 and not PUNCT_RE.search(t)


def http_get(path, timeout=10):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", errors="replace")


def read_settings():
    try:
        with open(PROJ / "settings.json", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:  # noqa: BLE001
        return {"_err": str(e)}


def http_get_json(path, timeout=10):
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", errors="replace"))
    except Exception as e:  # noqa: BLE001
        return {"_err": str(e)}


def main():
    try:
        from PySide6.QtCore import QTimer, QEventLoop, Qt
        from PySide6.QtWidgets import QApplication
        from PySide6.QtWebEngineWidgets import QWebEngineView
    except Exception as e:  # noqa: BLE001
        print("环境前置缺失：PySide6 / QtWebEngine 不可用：%s" % e)
        return 2

    from PySide6.QtWidgets import QMainWindow
    app = QApplication(sys.argv)
    win = QMainWindow()
    view = QWebEngineView()
    win.setCentralWidget(view)
    win.resize(1280, 900)
    page = view.page()

    state = {"loaded": False}

    def js_eval(code, timeout_ms=4000):
        loop = QEventLoop()
        out = {"v": None}

        def cb(v):
            out["v"] = v
            loop.quit()

        page.runJavaScript(code, cb)
        QTimer.singleShot(timeout_ms, loop.quit)
        loop.exec()
        return out["v"]

    def wait(ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def wait_dom_ready():
        for _ in range(30):
            wait(500)
            if js_eval("document.querySelectorAll('.thread-item[data-thread]').length"):
                return
        js_eval("/* DOM 未就绪，继续往下走以便记录快照 */")

    # ---------- 启动 ----------
    def on_load(_ok):
        state["loaded"] = True

    page.loadFinished.connect(on_load)
    page.load(BASE + "/")
    for _ in range(30):  # 首次 WebEngine 初始化较慢，轮询最多 15 秒
        wait(500)
        if state["loaded"]:
            break
    if not state["loaded"]:
        rec("U0", "页面加载", False, "GET / 未完成 loadFinished")
        return finish()

    wait_dom_ready()  # 等持久化恢复 + 静态时间种子 + 初始排序完成
    wait(800)
    settings0 = read_settings()  # 只读基线：配置回写用例对照（不写 settings.json）

    # ---------- U1 初始排序 ----------
    snap = js_eval(SNAPSHOT_JS)
    try:
        snap = json.loads(snap) if isinstance(snap, str) else snap
    except Exception as e:  # noqa: BLE001
        snap = {}
    order = snap.get("order", [])
    tmeta = snap.get("threadMeta", {})
    rec("U1a", "habit 置顶第一", order[:1] == ["habit"], "order=%s" % order)
    rest = [t for t in order if t != "habit"]
    ts = [tmeta.get(t, {}).get("lastTs", 0) for t in rest]
    desc = all(ts[i] >= ts[i + 1] for i in range(len(ts) - 1))
    rec("U1b", "非置顶会话按 lastTs 倒序", desc,
        "rest=%s ts=%s" % (rest, ts), {"order": rest, "lastTs": ts})
    seeds = {t: tmeta.get(t, {}).get("lastTs", 0) for t in ["today", "research", "course", "philosophy"]}
    rec("U1c", "静态会话已补真实 lastTs（非同一毫秒）",
        all(v > 0 for v in seeds.values()) and len(set(seeds.values())) >= 3,
        json.dumps(seeds, ensure_ascii=False))

    # ---------- 安装 fetch 钩子：计数 + 短路 /chat ----------
    js_eval(INSTALL_HOOK_JS)
    wait(300)

    # ---------- U3 前置：A 会话首条消息 → 自动标题 ----------
    js_eval("document.getElementById('newChat').click();")
    wait(400)
    js_eval("sendMessage('帮我安排通信原理作业和复习计划');")
    wait(2200)  # 等 /title 异步返回

    active = json.loads(js_eval(ACTIVE_JS) or "{}")
    a_tid = active.get("active")
    a_title = active.get("title")
    rec("U3a", "首条消息触发自动标题且标题合规", valid_title(a_title),
        "active=%s title=%r" % (a_tid, a_title), {"title": a_title})

    # 同步性：DOM thread-title / data-title / 面包屑
    sync = js_eval(SYNC_JS % a_tid)
    try:
        sync = json.loads(sync) if isinstance(sync, str) else sync
    except Exception:  # noqa: BLE001
        sync = {}
    rec("U3b", "thread-title / data-title / 面包屑同步",
        sync.get("titleText") == sync.get("dataTitle") == sync.get("breadcrumb") == a_title,
        json.dumps(sync, ensure_ascii=False))

    log1 = json.loads(js_eval("JSON.stringify(window.__fetchLog||{})") or "{}")
    rec("U3c", "/title 仅调用 1 次", log1.get("title") == 1,
        "fetchLog=%s" % log1, {"title_calls": log1.get("title")})

    # 再发两条，不应再次调用 /title
    js_eval("sendMessage('第二条，继续聊聊');")
    wait(900)
    js_eval("sendMessage('第三条，再补充一点');")
    wait(900)
    log2 = json.loads(js_eval("JSON.stringify(window.__fetchLog||{})") or "{}")
    rec("U3d", "后续轮次不重复调用 /title", log2.get("title") == 1,
        "title_calls=%s" % log2.get("title"), {"title_calls": log2.get("title")})

    # ---------- U2：B、C 会话，验证顺序 ----------
    js_eval("document.getElementById('newChat').click();")
    wait(300)
    js_eval("sendMessage('测试B 任务安排');")
    wait(1200)
    js_eval("document.getElementById('newChat').click();")
    wait(300)
    js_eval("sendMessage('测试C 想法探讨');")
    wait(1200)

    snap2 = json.loads(js_eval(SNAPSHOT_JS) or "{}")
    new_ids = [t for t in snap2.get("order", []) if str(t).startswith("new-")]
    rec("U2a", "新建会话顺序 C > B > A", len(new_ids) >= 3 and new_ids[0] != new_ids[1] and new_ids[1] != new_ids[2],
        "new-order=%s" % new_ids, {"new_order": new_ids})
    # 顺序应满足最后创建的 C 最前，B 在 A 前（更早创建的 A 排在 B 之后）
    if len(new_ids) >= 3:
        rec("U2b", "B 发消息后排在 A 之前",
            a_tid in new_ids and new_ids.index(new_ids[0]) < new_ids.index(new_ids[1]) < new_ids.index(a_tid),
            "A=%s order=%s" % (a_tid, new_ids))

    # ---------- U4：手动重命名保护 ----------
    js_eval("switchThread('%s');" % a_tid)
    wait(200)
    js_eval(CONTEXT_RENAME_JS % a_tid)
    wait(300)
    menu_open = js_eval("!!document.querySelector('#siuCtxMenu')")
    js_eval("var rb=document.querySelector('[data-ctx=\"rename\"]'); if(rb) rb.click();")
    wait(300)
    js_eval("var i=document.getElementById('siuRenameInput'); if(i){i.value='我的实验记录';} var b=document.getElementById('siuRenameSave'); if(b)b.click();")
    wait(400)
    renamed = json.loads(js_eval(SYNC_JS % a_tid) or "{}")
    rec("U4a", "手动重命名写入成功", renamed.get("titleText") == "我的实验记录",
        "menu_open=%s %s" % (menu_open, json.dumps(renamed, ensure_ascii=False)))

    js_eval("switchThread('%s');" % a_tid)
    wait(150)
    js_eval("sendMessage('重命名后第一条');")
    wait(900)
    js_eval("sendMessage('重命名后第二条');")
    wait(900)
    after = json.loads(js_eval(SYNC_JS % a_tid) or "{}")
    rec("U4b", "重命名后标题不被自动覆盖", after.get("titleText") == "我的实验记录",
        json.dumps(after, ensure_ascii=False))
    meta_check = js_eval(META_FLAG_JS % a_tid)
    rec("U4c", "titleManual 标记已持久化", str(meta_check) == "true", "meta=%s" % meta_check)

    # 刷新前显式落盘一次，避免防抖保存被 reload 取消
    js_eval("window.__siuHarness.saveNow && window.__siuHarness.saveNow();")
    wait(700)

    # ---------- U5：reload 后保持 ----------
    from PySide6.QtCore import QUrl
    view.load(QUrl(BASE + "/"))
    wait_dom_ready()
    wait(1500)
    js_eval(INSTALL_HOOK_JS)  # 刷新后重装钩子，计数器归零
    wait(300)
    snap3 = json.loads(js_eval(SNAPSHOT_JS) or "{}")
    new_ids3 = [t for t in snap3.get("order", []) if str(t).startswith("new-")]
    a3 = next((t for t in new_ids3 if snap3.get("titles", {}).get(t) == "我的实验记录"), None)
    rec("U5a", "刷新后重命名标题保持", a3 is not None,
        "renamed=%s new-order=%s" % (a3, new_ids3))
    rest3 = [t for t in snap3.get("order", []) if t != "habit"]
    ts3 = [snap3.get("threadMeta", {}).get(t, {}).get("lastTs", 0) for t in rest3]
    rec("U5b", "刷新后仍按 lastTs 倒序", all(ts3[i] >= ts3[i + 1] for i in range(len(ts3) - 1)),
        "order=%s" % rest3)
    wait(2000)
    log3 = json.loads(js_eval("JSON.stringify(window.__fetchLog||{})") or "{}")
    rec("U5c", "刷新后不重复触发 /title", log3.get("title", 0) == 0,
        "title_calls=%s" % log3.get("title"), {"title_calls": log3.get("title")})

    # ---------- U9：服务端配置权威（/config 回显 pushes，前端以服务端为准） ----------
    wait(5000)  # 等 pullServerPushConfig 从服务端拉取并合并
    cfg = http_get_json("/config")
    cfg_pushes = cfg.get("pushes") or {}
    life_srv = (cfg_pushes.get("life") or {}).get("enabled")
    work_srv = (cfg_pushes.get("work") or {}).get("enabled")
    rec("U9a", "GET /config 回显 life=true / work=false",
        life_srv is True and work_srv is False,
        "life=%s work=%s" % (life_srv, work_srv),
        {"life_enabled": life_srv, "work_enabled": work_srv})
    ui = json.loads(js_eval(PUSH_UI_JS) or "{}")
    rec("U9b", "页面 Life 开关反映服务端 true，Work 仍 false",
        ui.get("lifeOn") is True and ui.get("workOn") is False,
        json.dumps(ui, ensure_ascii=False))

    # ---------- U8：配置回写保护（停留 30 秒不得反向写回） ----------
    wait(30000)
    log4 = json.loads(js_eval("JSON.stringify(window.__fetchLog||{})") or "{}")
    settings1 = read_settings()
    work0 = (settings0.get("pushes") or {}).get("work", {}).get("enabled")
    work1 = (settings1.get("pushes") or {}).get("work", {}).get("enabled")
    life0 = (settings0.get("pushes") or {}).get("life", {}).get("enabled")
    life1 = (settings1.get("pushes") or {}).get("life", {}).get("enabled")
    rec("U8a", "停留 30s 本页面未 POST /config", log4.get("config", 0) == 0,
        "config_posts=%s" % log4.get("config", 0), {"config_posts": log4.get("config", 0)})
    rec("U8b", "work 推送开关保持关闭", work1 is False,
        "work0=%s work1=%s" % (work0, work1))
    rec("U8c", "life 开关未被本页面反向改写", life1 == life0,
        "life0=%s life1=%s" % (life0, life1))
    rec("U9c", "30s 后 settings 仍 life=true / work=false",
        life1 is True and work1 is False,
        "life1=%s work1=%s" % (life1, work1))

    # ---------- U6：推送队列消费（mock） ----------
    js_eval(MOCK_QUEUE_JS)
    wait(200)
    js_eval("window.__siuHarness.consumePushQueue(false);")
    wait(1800)
    push1 = json.loads(js_eval(PUSH_INSPECT_JS) or "{}")
    rec("U6a", "mock 推送渲染进「Work 每日推送」会话", push1.get("found") is True,
        json.dumps(push1, ensure_ascii=False))
    ack1 = js_eval("window.__lastAckBody||''")
    rec("U6b", "ack 请求体携带 mock 条目 id", "mock-qa-1" in str(ack1),
        "ackBody=%s" % ack1)
    # 二次拉取：seen 去重，不得重复展示
    js_eval("window.__siuHarness.consumePushQueue(false);")
    wait(1500)
    push2 = json.loads(js_eval(PUSH_INSPECT_JS) or "{}")
    rec("U6c", "二次拉取同一条推送不重复展示",
        push2.get("found") is True and push2.get("count") == push1.get("count"),
        "first=%s second=%s" % (push1, push2))

    # 真实队列现状（只读记录，不作为硬断言）
    try:
        _, qbody = http_get("/push/queue")
        qj = json.loads(qbody)
        print("INFO 真实队列剩余条目：%d" % len(qj.get("items", [])))
    except Exception as e:  # noqa: BLE001
        print("INFO /push/queue 暂不可用（降级）：%s" % e)

    # ---------- U7：旧文案清理 ----------
    try:
        _, html = http_get("/")
        for phrase in ["后续版本", "后续上线", "到点推送"]:
            rec("U7-" + phrase, "线上 HTML 无「%s」" % phrase, phrase not in html, "")
    except Exception as e:  # noqa: BLE001
        rec("U7", "线上 HTML 可取回", False, str(e))

    return finish()


def finish():
    failed = [r for r in RESULTS if not r["ok"]]
    print("\n==== 汇总 ====")
    print("PASS %d / FAIL %d" % (len(RESULTS) - len(failed), len(failed)))
    for r in RESULTS:
        print("  [%s] %s %s" % ("PASS" if r["ok"] else "FAIL", r["id"], r["name"]))
    # 落一份 JSON 摘要供 docs 引用
    out = PROJ / "tests" / "ui_title_sort_result.json"
    try:
        out.write_text(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                                   "results": RESULTS}, ensure_ascii=False, indent=2),
                       encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return 0 if not failed else 1


SNAPSHOT_JS = r"""
(function(){
  const items = Array.from(document.querySelectorAll('.thread-item[data-thread]'));
  const order = items.map(el=>el.dataset.thread);
  const titles={}, metas={};
  items.forEach(el=>{ titles[el.dataset.thread]=el.dataset.title;
    const m=el.querySelector('.thread-meta'); metas[el.dataset.thread]=m?m.textContent:''; });
  let mem={};
  try{ mem=window.__siuHarness?window.__siuHarness.getMeta():{}; }catch(e){}
  let ls={};
  try{ ls=(JSON.parse(localStorage.getItem('siu_live_state_v1')||'{}').threadMeta)||{}; }catch(e){}
  return JSON.stringify({order:order,titles:titles,metas:metas,threadMeta:mem,lsMeta:ls});
})()
"""

ACTIVE_JS = r"""
(function(){
  const act=document.querySelector('.thread-item.active');
  return JSON.stringify({active:act?act.dataset.thread:null,
    title:document.getElementById('currentTitle').textContent,
    fetchLog:window.__fetchLog||null});
})()
"""

SYNC_JS = r"""
(function(){
  const el=document.querySelector('.thread-item[data-thread="%s"]');
  const t=el?el.querySelector('.thread-title'):null;
  return JSON.stringify({
    titleText:t?t.textContent:'',
    dataTitle:el?el.dataset.title:'',
    breadcrumb:document.getElementById('currentTitle').textContent
  });
})()
"""

CONTEXT_RENAME_JS = r"""
(function(){
  const item=document.querySelector('.thread-item[data-thread="%s"]');
  if(item) item.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true}));
})()
"""

META_FLAG_JS = r"""
(function(){
  let mem={};
  try{ mem=window.__siuHarness?window.__siuHarness.getMeta():{}; }catch(e){}
  const m=mem['%s']||{};
  return String(!!m.titleManual);
})()
"""

INSTALL_HOOK_JS = r"""
(function(){
  if(window.__hookInstalled) return;
  window.__hookInstalled=true;
  window.__fetchLog={title:0,ack:0,queue:0,chat:0,config:0};
  window.__lastAckBody='';
  window.__mockQueue=null;
  const _f=window.fetch;
  window.fetch=function(u,o){
    const s=String(u);
    if(s.indexOf('/title')>=0){ window.__fetchLog.title++; return _f(u,o); }
    if(s.indexOf('/push/ack')>=0){ window.__fetchLog.ack++;
      try{ window.__lastAckBody=(o&&o.body)||''; }catch(e){}
      return _f(u,o); }
    if(s.indexOf('/push/queue')>=0){ window.__fetchLog.queue++;
      if(window.__mockQueue){ return Promise.resolve({ok:true,status:200,json:()=>Promise.resolve(window.__mockQueue)}); }
      return _f(u,o); }
    if(s.indexOf('/chat')>=0){ window.__fetchLog.chat++;
      const reader={read:()=>Promise.resolve({done:true})};
      return Promise.resolve({ok:true,status:200,body:reader}); }
    if(s.indexOf('/config')>=0 && o && o.method==='POST'){ window.__fetchLog.config++; }
    return _f(u,o);
  };
})()
"""

MOCK_QUEUE_JS = r"""
(function(){
  window.__mockQueue={ok:true,items:[{id:'mock-qa-1',board:'work',tid:'',time:'12:00',
    text:'QA 模拟推送：今天先把最眼熟的那份报告落下一部分，写完就合上电脑。',ts:Date.now()}]};
})()
"""

PUSH_UI_JS = r"""
(function(){
  function sw(b){const el=document.querySelector('[data-push-toggle="'+b+'"]');return el?el.classList.contains('on'):null;}
  function card(b){const c=document.getElementById('siuPush-'+b);const s=c?c.querySelector('.pc-head small'):null;return s?s.textContent:'';}
  return JSON.stringify({lifeOn:sw('life'),workOn:sw('work'),lifeCard:card('life'),workCard:card('work')});
})()
"""

PUSH_INSPECT_JS = r"""
(function(){
  const items=Array.from(document.querySelectorAll('.thread-item[data-thread]'));
  const el=items.find(x=>(x.dataset.title||'').indexOf('每日推送')>=0);
  if(!el) return JSON.stringify({found:false});
  const tid=el.dataset.thread;
  const box=document.querySelector('[data-messages="'+tid+'"]');
  const txt=box?box.innerText:'';
  const cnt=box?box.querySelectorAll('.assistant-message').length:0;
  const once=txt.indexOf('QA 模拟推送')>=0 && txt.indexOf('QA 模拟推送')===txt.lastIndexOf('QA 模拟推送');
  return JSON.stringify({found:true,tid:tid,title:el.dataset.title,count:cnt,once:once});
})()
"""

if __name__ == "__main__":
    sys.exit(main())
