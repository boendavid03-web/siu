# -*- coding: utf-8 -*-
"""SIU 2.3 Studio 真实 Chromium E2E：科研论文管理模块完整闭环。

覆盖流程（对应 CONTRACT §3 路由 / §4.1 测试钩子）：
  启动隔离后端（Backend，SIU_SINGLE_USER=1）+ 真实 Chrome → openStudio 安装模块
  → Work tab / pane 渲染 → 录入记录 → 刷新持久化 → revise 加字段 → 升级
  → 旧数据保留 → 版本面板 → 回滚旧版本 → 恢复新版本 → 接口级交叉验证。

注意（本轮交付边界）：
  后端 /studio 路由（siu_studio/routes.py）与 studio_ui.js 由集成线 / C 线接线，
  本脚本在路由就绪后即可真跑；本轮只做 py_compile 语法自检 + 选择器与契约核对，
  不跳过主流程、不伪造运行结果。严禁访问 127.0.0.1:8787，不联网、不调真实模型。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mock_llm_server import MockLLM  # noqa: E402
from siu_e2e_support import Backend, Browser, prepare_appdir, wait_js  # noqa: E402

HERE = Path(__file__).resolve().parent
OUT = HERE / "e2e_logs"
OUT.mkdir(exist_ok=True)
RESULTS = []

# ---- 合成数据（不含任何真实用户信息）----
DESC = "我要管理科研论文：标题、期刊、状态、投稿日期"
PAPER_A = "Test Paper A"
PAPER_B = "Test Paper B"
PAPER_C = "Test Paper C"
PAPER_C_TITLE2 = "Test Paper C-renamed"
GITHUB_URL = "https://github.com/example/siu-paper-c"
REVISE_INSTRUCTION = "加一个字段：笔记，长文本"
LINK_INSTRUCTION = "加一个字段：链接"
MODULE_KEYWORD = "科研论文"


# ---------------------------------------------------------------- 断言记录
def rec(case, expect, actual, verdict, evidence=""):
    RESULTS.append({"case": case, "expect": expect, "actual": actual,
                    "verdict": verdict, "evidence": evidence})
    print("[%s] %s | expect=%s | actual=%s" % (verdict, case, expect, actual), flush=True)


def ok(case, cond, expect, actual, evidence=""):
    rec(case, expect, actual, "PASS" if cond else "FAIL", evidence)
    return bool(cond)


def poll(fn, timeout=15.0, interval=0.4):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            last = fn()
            if last:
                return last
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(interval)
    return last


# ---------------------------------------------------------------- 浏览器小工具
def _pane_js(mid: str) -> str:
    return """(function(){
      var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
      if (!p) p = document.querySelector('.siu-mod-pane:not(.hidden)');
      return p;
    })()""" % mid


def field_present(br: Browser, mid: str, key: str) -> bool:
    js = """(function(){
      var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
      if (!p) return false;
      return !!p.querySelector('[data-studio-field="%s"]');
    })()""" % (mid, key)
    return bool(br.ev(js))


def fill_field(br: Browser, mid: str, key: str, value: str) -> dict:
    js = """(function(){
      var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
      if (!p) return {ok:false, reason:'pane missing'};
      var f = p.querySelector('[data-studio-field="%s"]');
      if (!f) return {ok:false, reason:'field missing: %s'};
      f.value = %s;
      f.dispatchEvent(new Event('input', {bubbles:true}));
      f.dispatchEvent(new Event('change', {bubbles:true}));
      return {ok:true};
    })()""" % (mid, key, key, json.dumps(value, ensure_ascii=False))
    return br.ev(js) or {}


def pane_records(br: Browser, mid: str) -> list:
    js = """(function(){
      var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
      if (!p) p = document.querySelector('.siu-mod-pane:not(.hidden)');
      if (!p) return [];
      return Array.prototype.slice.call(p.querySelectorAll('[data-studio-records] .studio-record'))
        .map(function(r){ return (r.textContent || '').replace(/\\s+/g, ' ').trim(); });
    })()""" % mid
    return br.ev(js) or []


def _tab_match_js(mid: str, name: str) -> str:
    return """(function(){
      var scope = document.querySelector('#siuWorkTabs') || document;
      var tabs = Array.prototype.slice.call(scope.querySelectorAll(
        '[data-studio-tab], [data-mod-id], [data-mod-key], button.siu-mod-tab, button'));
      var mid = %s, name = %s;
      function match(t) {
        if (mid && (t.getAttribute('data-studio-tab') === mid ||
                    t.getAttribute('data-mod-key') === 'st-' + mid ||
                    t.getAttribute('data-mod-id') === mid)) return true;
        return (t.textContent || '').indexOf(name) >= 0;
      }
      var hit = tabs.filter(match)[0];
      if (!hit) return {found: false};
      return {found: true, text: (hit.textContent || '').trim(),
              modKey: hit.getAttribute('data-mod-key') || '',
              modId: hit.getAttribute('data-mod-id') || '',
              studioTab: hit.getAttribute('data-studio-tab') || ''};
    })()""" % (json.dumps(mid, ensure_ascii=False), json.dumps(name, ensure_ascii=False))


def tab_present_js(mid: str, name: str) -> str:
    return """(function(){
      var scope = document.querySelector('#siuWorkTabs') || document;
      var tabs = Array.prototype.slice.call(scope.querySelectorAll(
        '[data-studio-tab], [data-mod-id], [data-mod-key], button.siu-mod-tab, button'));
      var mid = %s, name = %s;
      function match(t) {
        if (mid && (t.getAttribute('data-studio-tab') === mid ||
                    t.getAttribute('data-mod-key') === 'st-' + mid ||
                    t.getAttribute('data-mod-id') === mid)) return true;
        return (t.textContent || '').indexOf(name) >= 0;
      }
      return tabs.some(match);
    })()""" % (json.dumps(mid, ensure_ascii=False), json.dumps(name, ensure_ascii=False))


def find_studio_tab(br: Browser, name: str, mid: str = "") -> dict:
    return br.ev(_tab_match_js(mid, name)) or {}


def click_studio_tab(br: Browser, name: str, mid: str = "") -> bool:
    js = """(function(){
      var scope = document.querySelector('#siuWorkTabs') || document;
      var tabs = Array.prototype.slice.call(scope.querySelectorAll(
        '[data-studio-tab], [data-mod-id], [data-mod-key], button.siu-mod-tab, button'));
      var mid = %s, name = %s;
      function match(t) {
        if (mid && (t.getAttribute('data-studio-tab') === mid ||
                    t.getAttribute('data-mod-key') === 'st-' + mid ||
                    t.getAttribute('data-mod-id') === mid)) return true;
        return (t.textContent || '').indexOf(name) >= 0;
      }
      var hit = tabs.filter(match)[0];
      if (hit) { hit.click(); return true; }
      return false;
    })()""" % (json.dumps(mid, ensure_ascii=False), json.dumps(name, ensure_ascii=False))
    return bool(br.ev(js))


def modal_visible(br: Browser, sel: str = "#siuStudioModal") -> bool:
    js = """(function(){
      var m = document.querySelector(%s);
      if (!m) return false;
      return getComputedStyle(m).display !== 'none';
    })()""" % json.dumps(sel)
    return bool(br.ev(js))


def raw_head(be: Backend, path: str):
    """不走 Backend.req 的 JSON 解码，取原始状态码 / Content-Type。"""
    req = urllib.request.Request(be.base + path, headers={"Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        return e.code, ""


def find_module(be: Backend) -> dict | None:
    _code, j = be.req("/studio/modules")
    items = (j or {}).get("items") or []
    hit = [m for m in items if MODULE_KEYWORD in str(m.get("name", "") + m.get("description", ""))]
    return hit[0] if hit else None


def _module_manifest_keys(be: Backend, mid: str) -> set[str]:
    _code, m = be.req("/studio/modules/%s" % mid)
    manifest = (m or {}).get("manifest") or {}
    return {f["key"] for f in manifest.get("schema", {}).get("fields", [])
            if isinstance(f, dict) and isinstance(f.get("key"), str)}


class MultiUserBackend(Backend):
    """多账号模式隔离后端。

    照抄 ``Backend.start()`` 的启动环境，仅把 ``SIU_SINGLE_USER`` 改成 ``0``；
    不修改 ``siu_e2e_support.py``。邀请码在 appdir 的 ``siu_invites.json`` 里预置。
    """

    def start(self) -> "MultiUserBackend":
        env = os.environ.copy()
        env.update({
            "SIU_PROXY_PORT": str(self.port),
            "SIU_SINGLE_USER": "0",
            "SIU_LLM_PROVIDER": "ollama",
            "SIU_LLM_BASE_URL": self.llm_base,
            "SIU_LLM_MODEL": "mock-model",
            "SIU_LLM_API_KEY": "mock-key",
            "PYTHONIOENCODING": "utf-8",
        })
        fh = open(self.log, "a", encoding="utf-8")
        self.proc = subprocess.Popen(
            [sys.executable, "siu_deepseek_proxy.py"],
            cwd=str(self.appdir), env=env, stdout=fh, stderr=subprocess.STDOUT)
        deadline = time.time() + 40
        while time.time() < deadline:
            try:
                code, _ = self.req("/health")
                if code == 200:
                    return self
            except Exception:  # noqa: BLE001
                pass
            if self.proc.poll() is not None:
                raise RuntimeError(
                    "backend exited early:\n" +
                    self.log.read_text(encoding="utf-8", errors="replace")[-4000:])
            time.sleep(0.4)
        raise RuntimeError("backend not ready in 40s")


def _auth_req(base: str, token: str, path: str, method: str = "GET", body=None):
    """带 X-SIU-Token 的 JSON 请求；返回 (HTTP 状态码, 响应 dict)。"""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if token:
        headers["X-SIU-Token"] = token
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            return e.code, json.loads(raw or "{}")
        except Exception:  # noqa: BLE001
            return e.code, {"raw": raw[:200]}


def run_isolation_checks() -> int:
    """跨账号隔离真实验证（独立函数，不启动浏览器）。

    甲注册 → 预览+安装 paper 模块 → 写 1 条记录；乙注册后断言：
    看不到甲的模块、访问详情/记录 404、写入被拒 404 且未落库。
    断言计入全局 RESULTS；返回退出码（0 全绿 / 1 有失败）。
    """
    iso_llm = MockLLM(reply="{}", host="127.0.0.1").start()
    be: MultiUserBackend | None = None
    try:
        appdir = prepare_appdir()
        # prepare_appdir 默认写空 codes；这里预置两个未使用邀请码。
        invites = {"codes": {
            "E2E-ALPHA": {"used": False},
            "E2E-BETA": {"used": False},
        }}
        (appdir / "siu_invites.json").write_text(
            json.dumps(invites, ensure_ascii=False), encoding="utf-8")

        be = MultiUserBackend(iso_llm.base_url + "/v1", appdir=appdir).start()
        print("isolation backend", be.base, "appdir", be.appdir, flush=True)

        # 甲注册
        code_a, reg_a = _auth_req(be.base, "", "/auth/register", "POST",
                                   {"name": "e2e-alpha", "password": "",
                                    "invite_code": "E2E-ALPHA"})
        token_a = (reg_a or {}).get("token") or ""
        ok("I1-甲账号注册成功", code_a == 200 and bool(token_a),
           "POST /auth/register 200 且返回 token", "code=%s" % code_a)
        if not token_a:
            return 1

        # 甲：预览 → 安装 → 写一条记录
        _p_code, preview = _auth_req(be.base, token_a, "/studio/preview", "POST",
                                      {"description": DESC})
        plan_token = (preview or {}).get("plan_token") or ""
        manifest = (preview or {}).get("manifest") or {}
        ok("I2-甲预览拿到 plan_token", bool(plan_token),
           "POST /studio/preview 返回 plan_token",
           "ok=%s" % (preview or {}).get("ok"))

        _i_code, install = _auth_req(be.base, token_a, "/studio/install", "POST",
                                     {"plan_token": plan_token, "manifest": manifest})
        ok("I3-甲安装 paper 模块", _i_code == 200 and (install or {}).get("ok") is True,
           "POST /studio/install 200", "code=%s" % _i_code)

        _r_code, rec = _auth_req(be.base, token_a,
                                  "/studio/modules/paper-manager/records",
                                  "POST", {"data": {"title": PAPER_A, "venue": "CVPR",
                                                    "status": "已投稿",
                                                    "submitted_on": "2026-12-01"}})
        ok("I4-甲写入一条记录", _r_code == 200 and (rec or {}).get("ok") is True,
           "POST records 200", "code=%s" % _r_code)

        # 乙注册
        code_b, reg_b = _auth_req(be.base, "", "/auth/register", "POST",
                                   {"name": "e2e-beta", "password": "",
                                    "invite_code": "E2E-BETA"})
        token_b = (reg_b or {}).get("token") or ""
        ok("I5-乙账号注册成功", code_b == 200 and bool(token_b),
           "POST /auth/register 200 且返回 token", "code=%s" % code_b)

        # 乙视角隔离断言
        _m_code, mods_b = _auth_req(be.base, token_b, "/studio/modules")
        beta_items = (mods_b or {}).get("items") or []
        ok("I6-乙看不到甲的模块", _m_code == 200 and not beta_items,
           "GET /studio/modules 为空", "items=%d" % len(beta_items))

        g1_code, g1 = _auth_req(be.base, token_b, "/studio/modules/paper-manager")
        ok("I7-乙访问甲模块详情 404",
           g1_code == 404 and (g1 or {}).get("code") == "not_found",
           "GET /studio/modules/<id> → 404 not_found",
           "code=%s body=%s" % (g1_code, json.dumps(g1, ensure_ascii=False)[:120]))

        g2_code, g2 = _auth_req(be.base, token_b,
                                "/studio/modules/paper-manager/records")
        ok("I8-乙读甲模块记录 404",
           g2_code == 404 and (g2 or {}).get("code") == "not_found",
           "GET records → 404 not_found", "code=%s" % g2_code)

        p_code, p_resp = _auth_req(be.base, token_b,
                                   "/studio/modules/paper-manager/records",
                                   "POST", {"data": {"title": "intruder"}})
        ok("I9-乙写不进甲模块（404 且未落库）",
           p_code == 404 and (p_resp or {}).get("code") == "not_found",
           "POST records → 404 not_found，不得写入成功", "code=%s" % p_code)

        # 复核：甲侧记录未被乙污染
        _a_code, a_recs = _auth_req(be.base, token_a,
                                    "/studio/modules/paper-manager/records")
        a_items = (a_recs or {}).get("items") or []
        ok("I10-甲侧记录未被乙污染", len(a_items) == 1,
           "甲 records 仍为 1 条", "total=%s" % (a_recs or {}).get("total"))
    finally:
        if be:
            be.stop()
        iso_llm.stop()

    fail = sum(1 for r in RESULTS if r["verdict"] != "PASS")
    return 0 if fail == 0 else 1


def regression_hint() -> str:
    # 用当前解释器路径，避免把任何本机绝对路径写进仓库
    py = sys.executable or "python"
    return (
        "==== 2.1 / 2.2 回归（由集成线在隔离实例执行，本脚本不复制其内容）====\n"
        "cd <仓库根目录>\n"
        "%s tests/e2e/e2e_2_1.py\n"
        "%s tests/e2e/e2e_2_2.py\n"
        "注意：两份脚本各自启动随机端口的隔离后端与 MockLLM；"
        "严禁访问 127.0.0.1:8787 与真实用户数据目录。"
        % (py, py)
    )


# ---------------------------------------------------------------- 主流程
def _run_browser_loop() -> int:
    llm = MockLLM(reply="{}", host="127.0.0.1").start()
    be: Backend | None = None
    br: Browser | None = None
    try:
        # ---- S1 隔离后端 + 真实 Chrome 打开 base ----
        be = Backend(llm.base_url + "/v1").start()
        print("backend", be.base, "appdir", be.appdir, flush=True)

        br = Browser()
        br.nav(be.base + "/", wait=4)
        wait_js(br, "!!(window.__siuHarness && document.getElementById('messageInput'))", 40)

        code, legacy_health = be.req("/health")
        ok("S1a-隔离后端实例就绪", code == 200, "GET /health 200", code)

        loc = br.ev("location.href")
        ok("S1b-浏览器打开隔离实例", str(loc).startswith(be.base),
           "location 指向后端 base", loc)

        code_s, studio_health = be.req("/studio/health")
        ok("S1c-Studio 健康检查",
           code_s == 200 and (studio_health or {}).get("ok") is True,
           "GET /studio/health 返回 ok:true",
           json.dumps(studio_health, ensure_ascii=False)[:200])

        # ---- S2 openStudio：描述 → 预览 → 安装 ----
        open_res = br.ev("""(function(){
          if (!window.SIUStudio) return {ok:false, reason:'window.SIUStudio 未加载（studio_ui.js 未接线？）'};
          window.SIUStudio.openStudio();
          return {ok:true};
        })()""")
        ok("S2a-openStudio 弹窗可见",
           bool(wait_js(br, "!!document.querySelector('#siuStudioModal') && "
                            "getComputedStyle(document.querySelector('#siuStudioModal')).display!=='none'", 15)),
           "#siuStudioModal display 非 none", json.dumps(open_res, ensure_ascii=False))

        br.ev("""(function(){
          var t = document.querySelector('#siuStudioDesc');
          if (!t) return false;
          t.value = %s;
          t.dispatchEvent(new Event('input', {bubbles:true}));
          return true;
        })()""" % json.dumps(DESC, ensure_ascii=False))

        # 触发预览：契约未给预览按钮稳定 id；命中「预览」文案按钮或 data-studio-preview 即点，否则视为实时预览。
        br.ev("""(function(){
          var modal = document.querySelector('#siuStudioModal');
          if (!modal) return false;
          var btn = modal.querySelector('[data-studio-preview]') ||
            Array.prototype.slice.call(modal.querySelectorAll('button'))
              .filter(function(b){ return (b.textContent || '').indexOf('预览') >= 0; })[0];
          if (btn) { btn.click(); return true; }
          return false;
        })()""")

        prev = wait_js(br, """(function(){
          var p = document.querySelector('#siuStudioPreview');
          return p && (p.textContent || '').indexOf(%s) >= 0 ? p.textContent : '';
        })()""" % json.dumps(MODULE_KEYWORD, ensure_ascii=False), 15)
        ok("S2b-预览含模块名「科研论文」",
           bool(prev) and MODULE_KEYWORD in str(prev),
           "#siuStudioPreview 出现 科研论文", str(prev)[:200])

        prev_txt = br.ev("(function(){var p=document.querySelector('#siuStudioPreview');return p?p.textContent:'';})()") or ""
        field_labels = ["标题", "状态", "投稿日期"]
        missing = [x for x in field_labels if x not in prev_txt]
        ok("S2c-预览含字段名", not missing,
           "预览出现 标题/状态/投稿日期", "missing=%s" % missing)

        br.ev("""(function(){
          var b = document.querySelector('#siuStudioInstall');
          if (b) { b.click(); return true; }
          return false;
        })()""")

        mod = poll(lambda: find_module(be), timeout=20)
        ok("S2d-安装后模块进入后端", bool(mod),
           "/studio/modules 出现 科研论文 模块",
           json.dumps(mod, ensure_ascii=False)[:200] if mod else "none")
        mid = (mod or {}).get("id", "")

        # ---- S3 Work tab / pane 渲染 ----
        br.ev("(function(){var x=document.querySelector('[data-view=\"work\"]');if(x)x.click();return !!x;})()")
        time.sleep(0.6)

        # 安装后是「refresh 回来 → 宿主重渲染 tab」的异步链，最多等 8 秒。
        tab_hit = wait_js(br, tab_present_js(mid, MODULE_KEYWORD), 8)
        tab_info = find_studio_tab(br, MODULE_KEYWORD, mid)
        ok("S3a-Work 页出现模块 tab",
           bool(tab_hit),
           "tab 命中 data-studio-tab / data-mod-key=st-<id> / 文本匹配 科研论文",
           json.dumps(tab_info, ensure_ascii=False)[:200] if tab_info else "none")

        click_studio_tab(br, MODULE_KEYWORD)
        time.sleep(0.8)

        pane_ok = wait_js(br, """(function(){
          var ps = document.querySelectorAll('.siu-mod-pane[data-studio-id]');
          for (var i = 0; i < ps.length; i++) {
            if (ps[i].getAttribute('data-studio-id') === %s) return true;
          }
          return false;
        })()""" % json.dumps(mid), 15)
        ok("S3b-模块 pane 存在", bool(pane_ok),
           ".siu-mod-pane[data-studio-id] 存在", "mid=" + mid)

        ok("S3c-pane 含 title 字段", field_present(br, mid, "title"),
           '[data-studio-field="title"]', "")

        submit_present = bool(br.ev("""(function(){
          var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
          return !!(p && p.querySelector('[data-studio-submit]'));
        })()""" % mid))
        ok("S3d-pane 含提交按钮", submit_present, '[data-studio-submit]', "")

        # ---- S4 录入第一条记录 ----
        fill_field(br, mid, "title", PAPER_A)
        fill_field(br, mid, "venue", "CVPR")
        fill_field(br, mid, "status", "已投稿")
        fill_field(br, mid, "submitted_on", "2026-12-01")
        br.ev("""(function(){
          var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
          var b = p && p.querySelector('[data-studio-submit]');
          if (b) { b.click(); return true; }
          return false;
        })()""" % mid)

        recs = poll(lambda: [r for r in pane_records(br, mid) if PAPER_A in r], timeout=15)
        ok("S4a-提交后出现记录行", bool(recs),
           "[data-studio-records] .studio-record 出现",
           json.dumps(recs, ensure_ascii=False)[:200])
        ok("S4b-记录含 Test Paper A",
           bool(recs) and any(PAPER_A in r for r in recs),
           "记录文本含 Test Paper A", str(recs)[:200])

        api_recs = (be.req("/studio/modules/%s/records" % mid)[1].get("items") or [])
        ok("S4c-后端记录含 Test Paper A",
           any(PAPER_A in json.dumps(r.get("data", {}), ensure_ascii=False) for r in api_recs),
           "GET records 含 A", "total=%d" % len(api_recs))

        # ---- S5 刷新持久化（证明落后端，不是 localStorage）----
        br.reload(wait=4)
        br.ev("(function(){var x=document.querySelector('[data-view=\"work\"]');if(x)x.click();return !!x;})()")
        time.sleep(0.6)
        click_studio_tab(br, MODULE_KEYWORD)
        time.sleep(0.8)

        recs_after = wait_js(br, """(function(){
          var rs = Array.prototype.slice.call(
            document.querySelectorAll('[data-studio-records] .studio-record'))
            .map(function(r){ return r.textContent || ''; });
          return rs.some(function(t){ return t.indexOf(%s) >= 0; }) ? rs : [];
        })()""" % json.dumps(PAPER_A), 15)
        ok("S5a-刷新后记录仍在（非 localStorage）",
           bool(recs_after) and any(PAPER_A in r for r in (recs_after or [])),
           "Page.reload 后 DOM 仍显示 A",
           json.dumps(recs_after, ensure_ascii=False)[:200])

        api_recs2 = (be.req("/studio/modules/%s/records" % mid)[1].get("items") or [])
        ok("S5b-刷新后后端记录仍在",
           any(PAPER_A in json.dumps(r.get("data", {}), ensure_ascii=False) for r in api_recs2),
           "GET records 刷新后仍含 A", "total=%d" % len(api_recs2))

        # ---- S6 revise 加字段 → 升级（旧数据非破坏性）----
        br.ev("""(function(){
          if (!window.SIUStudio) return false;
          SIUStudio.revise(%s);
          return true;
        })()""" % json.dumps(mid))
        ins_visible = wait_js(br,
                              "!!document.querySelector('#siuStudioInstruction') && "
                              "getComputedStyle(document.querySelector('#siuStudioModal')).display!=='none'", 15)
        ok("S6a-revise 弹窗与指令框可见", bool(ins_visible),
           "#siuStudioInstruction 可见", "")

        br.ev("""(function(){
          var t = document.querySelector('#siuStudioInstruction');
          if (!t) return false;
          t.value = %s;
          t.dispatchEvent(new Event('input', {bubbles:true}));
          return true;
        })()""" % json.dumps(REVISE_INSTRUCTION, ensure_ascii=False))
        br.ev("""(function(){
          var m = document.querySelector('#siuStudioModal');
          if (!m) return false;
          var b = m.querySelector('[data-studio-preview]') ||
            Array.prototype.slice.call(m.querySelectorAll('button'))
              .filter(function(x){ return (x.textContent || '').indexOf('预览') >= 0; })[0];
          if (b) { b.click(); }
          return true;
        })()""")

        diff_txt = wait_js(br, """(function(){
          var p = document.querySelector('#siuStudioPreview');
          return p && (p.textContent || '').indexOf('笔记') >= 0 ? p.textContent : '';
        })()""", 15)
        ok("S6b-预览 diff 含新字段「笔记」",
           bool(diff_txt) and "笔记" in str(diff_txt),
           "#siuStudioPreview diff 出现 笔记", str(diff_txt)[:200])

        br.ev("""(function(){
          var b = document.querySelector('#siuStudioUpgrade');
          if (b) { b.click(); return true; }
          return false;
        })()""")

        note_after = wait_js(br, """(function(){
          var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
          return !!(p && p.querySelector('[data-studio-field="note"]'));
        })()""" % mid, 15)
        ok("S6c-升级后出现 note 字段", bool(note_after),
           '[data-studio-field="note"] 出现', "")

        recs6 = pane_records(br, mid)
        ok("S6d-升级后旧记录 A 仍可见", any(PAPER_A in r for r in recs6),
           "旧记录非破坏性保留", json.dumps(recs6, ensure_ascii=False)[:200])

        # ---- S7 用新字段录第二条，两条并存 ----
        fill_field(br, mid, "title", PAPER_B)
        fill_field(br, mid, "venue", "ICLR")
        fill_field(br, mid, "status", "撰写中")
        fill_field(br, mid, "submitted_on", "2026-12-05")
        fill_field(br, mid, "note", "第二轮补充笔记")
        br.ev("""(function(){
          var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
          var b = p && p.querySelector('[data-studio-submit]');
          if (b) { b.click(); return true; }
          return false;
        })()""" % mid)

        # 提交第二条后等列表刷新：轮询到 .studio-record ≥ 2（最多 8 秒），再做文本断言。
        wait_js(br, """(function(){
          var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
          if (!p) return false;
          return p.querySelectorAll('[data-studio-records] .studio-record').length >= 2;
        })()""" % mid, 8)
        recs7 = pane_records(br, mid)
        ok("S7a-两条记录并存", len(recs7) >= 2,
           ".studio-record ≥ 2", "count=%d" % len(recs7))
        ok("S7b-两条记录均可读出",
           any(PAPER_A in r for r in recs7) and any(PAPER_B in r for r in recs7),
           "A、B 均在列表", json.dumps(recs7, ensure_ascii=False)[:200])

        _code_r7, recs7_resp = be.req("/studio/modules/%s/records" % mid)
        api_total7 = (recs7_resp or {}).get("total")
        ok("S7c-records total 与页面记录数一致",
           api_total7 == len(recs7),
           "GET records total == .studio-record 数量",
           "api_total=%s dom=%d" % (api_total7, len(recs7)))

        # ---- S8 版本面板 → 回滚旧版本（旧数据保留）----
        br.ev("""(function(){
          if (!window.SIUStudio) return false;
          SIUStudio.showVersions(%s);
          return true;
        })()""" % json.dumps(mid))
        vers_panel = wait_js(br, "!!document.querySelector('#siuStudioVersions')", 15)
        ok("S8a-版本面板可见", bool(vers_panel), "#siuStudioVersions 存在", "")

        _code_v, vers = be.req("/studio/modules/%s/versions" % mid)
        v_items = (vers or {}).get("items") or []
        cur_ver = (vers or {}).get("current") or ""
        old_ver = next((v.get("version") for v in v_items
                        if not v.get("is_current") and v.get("version") != cur_ver), "0.1.0")
        ok("S8b-至少 2 个版本号", len(v_items) >= 2,
           "versions ≥ 2", json.dumps(v_items, ensure_ascii=False)[:200])

        # 版本列表异步加载：等回滚按钮渲染出来再点，避免点空
        wait_js(br, """(function(){
          return !!document.querySelector('[data-studio-rollback="%s"]');
        })()""" % old_ver, 15)

        br.ev("""(function(){
          var b = document.querySelector('[data-studio-rollback="%s"]');
          if (b) { b.click(); return true; }
          return false;
        })()""" % old_ver)

        # 先等接口侧 current 变成 old_ver（回滚已生效），再等 DOM 重渲染，避免时序抖动
        api_rolled = False
        for _ in range(30):
            _c, _v = be.req("/studio/modules/%s/versions" % mid)
            if ((_v or {}).get("current") or "") == old_ver:
                api_rolled = True
                break
            time.sleep(0.5)
        ok("S8c0-回滚已生效（接口 current == 旧版本）", api_rolled,
           "GET versions current == old_ver", "cur=%s old=%s" % (cur_ver, old_ver))

        note_gone = wait_js(br, """(function(){
          var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
          return !(p && p.querySelector('[data-studio-field="note"]'));
        })()""" % mid, 25)
        ok("S8c-回滚后 note 字段消失", bool(note_gone),
           "旧 schema 不含 note", "old_ver=" + old_ver)

        recs8 = pane_records(br, mid)
        ok("S8d-回滚后两条记录仍可读出",
           any(PAPER_A in r for r in recs8) and any(PAPER_B in r for r in recs8),
           "旧数据保留", json.dumps(recs8, ensure_ascii=False)[:200])

        _code_r8, recs8_resp = be.req("/studio/modules/%s/records" % mid)
        api_total8 = (recs8_resp or {}).get("total")
        ok("S8e-回滚后接口记录 total 仍为 2",
           api_total8 == 2,
           "GET records total == 2（非破坏性的接口级证据，不只靠 DOM）",
           "total=%s" % api_total8)

        # ---- S9 恢复新版本，字段回来、记录还在 ----
        br.ev("""(function(){
          if (!window.SIUStudio) return false;
          SIUStudio.showVersions(%s);
          return true;
        })()""" % json.dumps(mid))
        new_ver = cur_ver or "0.2.0"
        wait_js(br, """(function(){
          return !!document.querySelector('[data-studio-rollback="%s"]');
        })()""" % new_ver, 15)
        br.ev("""(function(){
          var b = document.querySelector('[data-studio-rollback="%s"]');
          if (b) { b.click(); return true; }
          return false;
        })()""" % new_ver)

        api_restored = False
        for _ in range(30):
            _c, _v = be.req("/studio/modules/%s/versions" % mid)
            if ((_v or {}).get("current") or "") == new_ver:
                api_restored = True
                break
            time.sleep(0.5)
        ok("S9a0-恢复已生效（接口 current == 新版本）", api_restored,
           "GET versions current == new_ver", "cur=%s new=%s" % (cur_ver, new_ver))

        note_back = wait_js(br, """(function(){
          var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
          return !!(p && p.querySelector('[data-studio-field="note"]'));
        })()""" % mid, 25)
        ok("S9a-恢复新版本后 note 字段回来", bool(note_back),
           "note 字段恢复", "new_ver=" + new_ver)

        recs9 = pane_records(br, mid)
        ok("S9b-恢复后两条记录还在",
           any(PAPER_A in r for r in recs9) and any(PAPER_B in r for r in recs9),
           "数据仍保留", json.dumps(recs9, ensure_ascii=False)[:200])

        # ---- S11 第二轮升级：新增链接字段（V2-only 遗留字段来源）----
        # 在浏览器页面上下文内 fetch 走 revise → upgrade 两阶段（真实 Chromium
        # 网络栈，命中隔离后端 / 随机端口 / 临时 appdir；不依赖弹窗按钮时序）。
        keys_before_link = _module_manifest_keys(be, mid)

        revise_res = br.ev("""(function(){
          return fetch('/studio/modules/%s/revise', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({instruction: %s})
          }).then(function(r){ return r.json().catch(function(){return {};}); });
        })()""" % (mid, json.dumps(LINK_INSTRUCTION, ensure_ascii=False)))
        ok("S11a-第二轮 revise 返回修订 manifest",
           bool(revise_res) and revise_res.get("ok") is True,
           "POST /revise 200 ok:true",
           json.dumps(revise_res, ensure_ascii=False)[:200])

        revised_manifest = (revise_res or {}).get("manifest") or {}
        revised_keys = {f["key"] for f in
                        revised_manifest.get("schema", {}).get("fields", [])
                        if isinstance(f, dict)}
        added_link_keys = sorted(revised_keys - keys_before_link)
        ok("S11b-预览 diff 含新增链接字段", len(added_link_keys) == 1,
           "manifest 新增恰好 1 个字段", "added=%s" % added_link_keys)
        link_key = added_link_keys[0] if added_link_keys else ""

        upgrade_res = br.ev("""(function(){
          return fetch('/studio/modules/%s/upgrade', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({plan_token: %s, manifest: %s})
          }).then(function(r){ return r.json().catch(function(){return {};}); });
        })()""" % (mid, json.dumps((revise_res or {}).get("plan_token") or ""),
                   json.dumps(revised_manifest, ensure_ascii=False)))
        ok("S11c-第二轮升级请求成功",
           bool(upgrade_res) and upgrade_res.get("ok") is True,
           "POST /upgrade 200 ok:true",
           json.dumps(upgrade_res, ensure_ascii=False)[:200])

        # 等后端 manifest 出现新增字段（升级两阶段生效后再读 key 集合）
        poll(lambda: _module_manifest_keys(be, mid) - keys_before_link, timeout=15)
        keys_after_link = _module_manifest_keys(be, mid)
        ok("S11c2-升级后后端字段集合含新链接字段",
           set(added_link_keys) <= keys_after_link,
           "GET module manifest 含 link", "keys=%s" % sorted(keys_after_link))

        _code_v11, vers11 = be.req("/studio/modules/%s/versions" % mid)
        latest_ver = (vers11 or {}).get("current") or new_ver

        # 升级后刷新页面，强制 pane 拉取最新 manifest（与 S5 持久化验证同一时序）
        br.reload(wait=4)
        br.ev("(function(){var x=document.querySelector('[data-view=\"work\"]');if(x)x.click();return !!x;})()")
        time.sleep(0.6)
        click_studio_tab(br, MODULE_KEYWORD)
        time.sleep(0.8)

        if link_key:
            link_field_back = wait_js(br, """(function(){
              var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
              return !!(p && p.querySelector('[data-studio-field="%s"]'));
            })()""" % (mid, link_key), 15)
            ok("S11d-升级后链接字段出现在表单", bool(link_field_back),
               '[data-studio-field="%s"] 出现' % link_key, "")
        else:
            ok("S11d-升级后链接字段出现在表单", False,
               "链接字段应出现在表单", "link_key 为空")

        # ---- S12 用新字段录第三条记录（写入链接）----
        fill_field(br, mid, "title", PAPER_C)
        fill_field(br, mid, "venue", "MIT Press")
        fill_field(br, mid, "status", "撰写中")
        fill_field(br, mid, "submitted_on", "2026-12-06")
        if link_key:
            fill_field(br, mid, link_key, GITHUB_URL)
        br.ev("""(function(){
          var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
          var b = p && p.querySelector('[data-studio-submit]');
          if (b) { b.click(); return true; }
          return false;
        })()""" % mid)

        wait_js(br, """(function(){
          var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
          if (!p) return false;
          return p.querySelectorAll('[data-studio-records] .studio-record').length >= 3;
        })()""" % mid, 10)

        api_recs_c = (be.req("/studio/modules/%s/records" % mid)[1].get("items") or [])
        rec_c = next((r for r in api_recs_c
                      if r.get("data", {}).get("title") == PAPER_C), None)
        ok("S12a-第三条记录已落库且含链接",
           rec_c is not None and bool(link_key) and
           rec_c["data"].get(link_key) == GITHUB_URL,
           "GET records 中 C 记录带链接",
           json.dumps(rec_c, ensure_ascii=False)[:200] if rec_c else "none")

        # ---- S13 回滚到原始 V1（链接字段在旧 Schema 下不可见）----
        br.ev("""(function(){
          if (!window.SIUStudio) return false;
          SIUStudio.showVersions(%s);
          return true;
        })()""" % json.dumps(mid))
        wait_js(br, "!!document.querySelector('#siuStudioVersions')", 15)
        # 版本列表异步加载：等回滚按钮渲染出来再点，避免点空
        wait_js(br, """(function(){
          return !!document.querySelector('[data-studio-rollback="%s"]');
        })()""" % old_ver, 15)

        br.ev("""(function(){
          var b = document.querySelector('[data-studio-rollback="%s"]');
          if (b) { b.click(); return true; }
          return false;
        })()""" % old_ver)

        api_rolled_back = False
        for _ in range(30):
            _c, _v = be.req("/studio/modules/%s/versions" % mid)
            if ((_v or {}).get("current") or "") == old_ver:
                api_rolled_back = True
                break
            time.sleep(0.5)
        ok("S13a-回滚已生效（current == 原始 V1）", api_rolled_back,
           "GET versions current == old_ver", "old=%s" % old_ver)

        if link_key:
            link_gone_v1 = wait_js(br, """(function(){
              var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
              return !(p && p.querySelector('[data-studio-field="%s"]'));
            })()""" % (mid, link_key), 25)
            ok("S13b-回滚后链接字段从表单消失", bool(link_gone_v1),
               "V1 schema 不含链接字段", "key=" + link_key)
        else:
            ok("S13b-回滚后链接字段从表单消失", True, "无链接字段可检查", "")

        # ---- S14 V1 视角下只改标题（update_record 不得丢弃遗留链接字段）----
        rec_c_rid = rec_c["rid"] if rec_c else ""
        upd_res = br.ev("""(function(){
          return fetch('/studio/modules/%s/records/%s', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({data: {title: %s}})
          }).then(function(r){ return r.json().catch(function(){return {};}); });
        })()""" % (mid, rec_c_rid,
                   json.dumps(PAPER_C_TITLE2, ensure_ascii=False)))
        ok("S14a-V1 下标题更新请求成功",
           bool(upd_res) and upd_res.get("ok") is True,
           "POST records/<rid> 200 ok:true",
           json.dumps(upd_res, ensure_ascii=False)[:200])

        # ---- S15 恢复到第二轮升级后的最新版本 ----
        br.ev("""(function(){
          if (!window.SIUStudio) return false;
          SIUStudio.showVersions(%s);
          return true;
        })()""" % json.dumps(mid))
        wait_js(br, """(function(){
          return !!document.querySelector('[data-studio-rollback="%s"]');
        })()""" % latest_ver, 15)
        br.ev("""(function(){
          var b = document.querySelector('[data-studio-rollback="%s"]');
          if (b) { b.click(); return true; }
          return false;
        })()""" % latest_ver)

        api_restored3 = False
        for _ in range(30):
            _c, _v = be.req("/studio/modules/%s/versions" % mid)
            if ((_v or {}).get("current") or "") == latest_ver:
                api_restored3 = True
                break
            time.sleep(0.5)
        ok("S15a-恢复已生效（current == 最新版本）", api_restored3,
           "GET versions current == latest", "latest=%s" % latest_ver)

        # ---- S16 交叉验证：遗留链接仍在，标题更新保留 ----
        api_recs_c2 = (be.req("/studio/modules/%s/records" % mid)[1].get("items") or [])
        rec_c2 = next((r for r in api_recs_c2
                       if r.get("data", {}).get("title") == PAPER_C_TITLE2), None)
        ok("S16a-恢复后 C 记录标题为更新后的值", rec_c2 is not None,
           "GET records 含改标题后的 C", "")
        ok("S16b-遗留链接字段未被回滚期更新丢弃",
           rec_c2 is not None and bool(link_key) and
           rec_c2["data"].get(link_key) == GITHUB_URL,
           "C 记录 data 仍带链接",
           json.dumps(rec_c2, ensure_ascii=False)[:200] if rec_c2 else "none")

        recs_dom = wait_js(br, """(function(){
          var rs = Array.prototype.slice.call(
            document.querySelectorAll('[data-studio-records] .studio-record'))
            .map(function(r){ return r.textContent || ''; });
          return rs.some(function(t){ return t.indexOf(%s) >= 0; }) ? rs : [];
        })()""" % json.dumps(PAPER_C_TITLE2, ensure_ascii=False), 15)
        ok("S16c-页面列表显示改标题后的 C",
           any(PAPER_C_TITLE2 in r for r in (recs_dom or [])),
           ".studio-record 含新标题", json.dumps(recs_dom, ensure_ascii=False)[:200])

        # ---- S10 接口级交叉验证 ----
        _code_m, mods = be.req("/studio/modules")
        items = (mods or {}).get("items") or []
        hit = [m for m in items if m.get("id") == mid]
        api_ver = hit[0].get("version") if hit else None

        _code_v2, vers2 = be.req("/studio/modules/%s/versions" % mid)
        cur_items = (vers2 or {}).get("items") or []
        cur_ver_api = next((v.get("version") for v in cur_items if v.get("is_current")), None)
        ok("S10a-modules 版本与 versions 当前版本自洽",
           bool(hit) and api_ver is not None and api_ver == cur_ver_api,
           "GET /studio/modules 的 version == /versions 中 is_current 的 version",
           "api=%s current=%s" % (api_ver, cur_ver_api))

        # 可选：pane 若渲染了版本号（[data-studio-version] / .studio-version），与接口一致；未渲染则跳过。
        pane_ver = br.ev("""(function(){
          var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]');
          if (!p) return '';
          var el = p.querySelector('[data-studio-version], .studio-version');
          return el ? el.textContent.trim() : '';
        })()""" % mid)
        if pane_ver:
            ok("S10d-页面版本号与接口一致", pane_ver == api_ver,
               "pane 版本号 == API version", "pane=%s api=%s" % (pane_ver, api_ver))
        else:
            print("[SKIP] S10d-页面未渲染版本号，跳过可选断言", flush=True)

        js_status, js_ct = raw_head(be, "/studio/ui.js")
        ok("S10b-/studio/ui.js 返回 200", js_status == 200,
           "GET /studio/ui.js 200", "status=%s ct=%s" % (js_status, js_ct))

    finally:
        try:
            if br:
                br.close()
        except Exception:  # noqa: BLE001
            pass
        if be:
            be.stop()
        llm.stop()

    return 0 if not any(r["verdict"] != "PASS" for r in RESULTS) else 1


def main() -> int:
    if "--regression" in sys.argv:
        print(regression_hint())
        return 0
    if "--isolation" in sys.argv:
        return run_isolation_checks()

    browser_rc = _run_browser_loop()
    # 主线跑完后执行跨账号隔离验证（独立函数，自带隔离后端实例，不启动浏览器）。
    iso_rc = run_isolation_checks()

    summary = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "results": RESULTS,
               "pass": sum(1 for r in RESULTS if r["verdict"] == "PASS"),
               "fail": sum(1 for r in RESULTS if r["verdict"] != "PASS")}
    (OUT / "e2e_2_3_result.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n" + regression_hint() + "\n", flush=True)
    print("\n== SUMMARY == pass=%d fail=%d" % (summary["pass"], summary["fail"]), flush=True)
    return 0 if summary["fail"] == 0 and browser_rc == 0 and iso_rc == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
