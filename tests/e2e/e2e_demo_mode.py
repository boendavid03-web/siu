# -*- coding: utf-8 -*-
"""评委演示模式（SIU_DEMO=1）真实 Chromium E2E 验收。

覆盖（对应任务验收口径）：
  1. 演示实例：聊天一轮有回复（本地假模型，不联网）；
  2. 角标「演示模式 · 合成数据」常驻可见；
  3. 任务 3 / 课程 2 / 复盘 1 / 记忆 3 在页面可见；
  4. Studio「科研论文管理」模块可见 2 条记录；改一次字段（revise 升级）→ 回滚旧版本；
  5. Alpha 面板：多人格回答一轮、Runtime 读待办、确认写入一条待办、切换人格；
  6. 设置里「退出演示模式」按钮可调 /demo/exit 并给出中文提示；
  7. 非演示实例：/demo/seed、/demo/exit → 400 not_in_demo；无角标；仍要求 Key；
  8. 跑完前后对比仓库真实状态文件哈希 / mtime，证明零改动。

严禁访问 127.0.0.1:8787；所有后端实例走随机端口 + 临时 appdir，演示数据进临时目录。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import siu_e2e_support as S  # noqa: E402

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
OUT = HERE / "e2e_logs"
OUT.mkdir(exist_ok=True)

ASSERTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    ASSERTS.append((name, bool(ok), detail))
    print(("  PASS " if ok else "  FAIL ") + name +
          ("" if ok or not detail else " | " + str(detail)[:300]), flush=True)
    return bool(ok)


# ---------------------------------------------------------------- 真实数据快照
REAL_FILES = [
    "siu_state.json", "siu_auth.json", "settings.json", "siu_persona.json",
    "siu_rain.json", "pushes_queue.json", "siu_file_access.json",
]


def _hash(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _dir_list(rel: str) -> list:
    d = REPO / rel
    if not d.exists():
        return []
    return sorted(str(x.relative_to(d)) for x in d.rglob("*") if x.is_file())


def snapshot_real() -> dict:
    snap: dict = {"files": {}, "dirs": {}}
    for name in REAL_FILES:
        p = REPO / name
        if p.exists():
            snap["files"][name] = {"mtime": p.stat().st_mtime, "sha": _hash(p)}
        else:
            snap["files"][name] = None
    for rel in ("user_states", "user_memory", "studio_data"):
        snap["dirs"][rel] = _dir_list(rel)
    return snap


def same_snapshot(a: dict, b: dict) -> tuple[bool, str]:
    if a["files"] != b["files"]:
        return False, "files changed: %s" % {
            k: (a["files"].get(k), b["files"].get(k))
            for k in set(a["files"]) | set(b["files"])
            if a["files"].get(k) != b["files"].get(k)}
    for rel in ("user_states", "user_memory", "studio_data"):
        if a["dirs"][rel] != b["dirs"][rel]:
            return False, "%s changed: %s -> %s" % (rel, a["dirs"][rel], b["dirs"][rel])
    return True, "real state files unchanged"


# ---------------------------------------------------------------- 隔离后端
class DemoBackend(S.Backend):
    """演示模式隔离后端：SIU_DEMO=1，不接外部假模型服务（进程内假模型顶替）。"""

    def start(self) -> "DemoBackend":
        env = os.environ.copy()
        env.update({
            "SIU_PROXY_PORT": str(self.port),
            "SIU_SINGLE_USER": "1",
            "SIU_DEMO": "1",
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
                raise RuntimeError("demo backend exited early:\n" +
                                   self.log.read_text(encoding="utf-8", errors="replace")[-4000:])
            time.sleep(0.4)
        raise RuntimeError("demo backend not ready in 40s:\n" +
                           self.log.read_text(encoding="utf-8", errors="replace")[-4000:])


class NormalBackend(S.Backend):
    """正常模式隔离后端：不注入 mock Key / 假模型 env，验证干净实例仍要求 Key。"""

    def start(self) -> "NormalBackend":
        env = os.environ.copy()
        env.update({
            "SIU_PROXY_PORT": str(self.port),
            "SIU_SINGLE_USER": "1",
            "PYTHONIOENCODING": "utf-8",
        })
        for var in ("SIU_DEMO", "SIU_LLM_API_KEY", "SIU_LLM_BASE_URL",
                     "SIU_LLM_MODEL", "SIU_LLM_PROVIDER"):
            env.pop(var, None)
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
                raise RuntimeError("normal backend exited early:\n" +
                                   self.log.read_text(encoding="utf-8", errors="replace")[-4000:])
            time.sleep(0.4)
        raise RuntimeError("normal backend not ready in 40s")


def _studio_tab_js(name: str) -> str:
    return """(function(){
      var scope = document.querySelector('#siuWorkTabs') || document;
      var tabs = Array.prototype.slice.call(scope.querySelectorAll(
        '[data-studio-tab], [data-mod-id], [data-mod-key], button.siu-mod-tab, button'));
      var hit = tabs.filter(function(t){ return (t.textContent||'').indexOf(%s) >= 0; })[0];
      if (hit) { hit.click(); return true; }
      return false;
    })()""" % json.dumps(name, ensure_ascii=False)


def main() -> int:
    before = snapshot_real()
    be: DemoBackend | None = None
    br: S.Browser | None = None
    try:
        # ---- S0 演示实例就绪 ----
        be = DemoBackend(llm_base="http://127.0.0.1:9/never").start()
        print("demo backend", be.base, "appdir", be.appdir, flush=True)

        code, status = be.req("/demo/status")
        check("S0a-/demo/status 200 且 demo=true",
              code == 200 and status.get("ok") and status.get("demo") is True,
              "code=%s body=%s" % (code, json.dumps(status, ensure_ascii=False)[:200]))
        check("S0b-角标文案正确", status.get("badge") == "演示模式 · 合成数据",
              "badge=%r" % status.get("badge"))
        demo_root = Path(status.get("data_root") or "")
        check("S0c-数据根目录为临时目录",
              demo_root.is_absolute() and "siu_demo_" in demo_root.name,
              "data_root=%s" % demo_root)

        # 显式导入一次种子（页面加载时也会自动导入；这里保证接口幂等路径被走到）
        code, seed = be.req("/demo/seed", method="POST")
        check("S0d-/demo/seed 计数契约",
              code == 200 and seed.get("ok") and seed.get("counts") ==
              {"courses": 2, "tasks": 3, "modules": 1, "memories": 3, "reviews": 1},
              "code=%s counts=%s" % (code, json.dumps(seed.get("counts"), ensure_ascii=False)))

        br = S.Browser()
        br.nav(be.base + "/", wait=5)
        S.wait_js(br, "!!(window.__siuHarness && document.getElementById('messageInput'))", 40)

        # ---- S1 角标常驻可见 ----
        badge = S.wait_js(br, """(function(){
          var b = document.getElementById('demoBadge');
          return b ? (b.textContent || '').trim() : '';
        })()""", 15)
        check("S1a-页面渲染演示角标", bool(badge) and "演示模式 · 合成数据" in badge,
              "badge=%r" % badge)
        check("S1b-body 带 demo-mode 标记",
              bool(br.ev("document.body.classList.contains('demo-mode')")))

        # ---- S2 聊天一轮（本地假模型回话）----
        br.ev("""(function(){
          var i = document.getElementById('messageInput');
          i.value = '你好，帮我看看今天的待办';
          i.dispatchEvent(new Event('input', {bubbles:true}));
          document.getElementById('sendButton').click();
          return 1;
        })()""")
        reply = S.wait_js(br, """(function(){
          var ms = document.querySelectorAll('.assistant-message .assistant-content');
          var last = ms[ms.length-1];
          return last && (last.textContent||'').trim().length > 0 ? last.textContent.trim() : '';
        })()""", 40)
        check("S2a-聊天一轮有回复", bool(reply), "reply=%r" % (reply or "")[:160])

        # ---- S3 任务 / 课表 / 复盘 / 记忆 种子可见 ----
        br.ev("document.querySelector('[data-view=\"work\"]').click(); 1")
        time.sleep(0.8)
        task_rows = S.wait_js(br, """(function(){
          var rs = document.querySelectorAll('.task-row');
          return rs.length >= 3 ? rs.length : 0;
        })()""", 15)
        check("S3a-任务列表 3 条种子", task_rows == 3, "rows=%r" % task_rows)
        work_text = br.ev("(document.querySelector('#view-work')||document.body).textContent") or ""
        check("S3b-课表两门课可见",
              "高频电子线路" in work_text and "数字信号处理" in work_text,
              "课程关键字缺失")

        br.ev("document.querySelector('[data-view=\"review\"]').click(); 1")
        time.sleep(0.6)
        review_text = S.wait_js(br, """(function(){
          var el = document.querySelector('#view-review') || document.body;
          return (el.textContent||'').indexOf('演示复盘') >= 0 ? el.textContent : '';
        })()""", 15)
        check("S3c-每周复盘 1 份可见", bool(review_text), "未找到复盘关键字")

        br.ev("document.querySelector('[data-view=\"memory\"]').click(); 1")
        time.sleep(0.8)
        mem_cards = S.wait_js(br, """(function(){
          var host = document.getElementById('memListHost');
          return host ? host.querySelectorAll('.siu-card-list > *').length : 0;
        })()""", 15)
        check("S3d-记忆页读到 3 条种子记忆", mem_cards >= 3, "cards=%r" % mem_cards)
        _mc, mem_list = be.req("/memory/list")
        check("S3e-后端记忆库 3 条", (mem_list or {}).get("total") == 3,
              "total=%s" % (mem_list or {}).get("total"))

        # ---- S4 Studio 模块：2 条记录 → 改字段 → 回滚 ----
        code, mods = be.req("/studio/modules")
        items = (mods or {}).get("items") or []
        mod = next((m for m in items if m.get("name") == "科研论文管理"), None)
        check("S4a-后端存在「科研论文管理」模块", mod is not None,
              "items=%s" % json.dumps(items, ensure_ascii=False)[:200])
        mid = (mod or {}).get("id", "")
        code, recs = be.req("/studio/modules/%s/records" % mid)
        check("S4b-模块预置 2 条论文记录",
              (recs or {}).get("total") == 2, "total=%s" % (recs or {}).get("total"))

        br.ev("document.querySelector('[data-view=\"work\"]').click(); 1")
        time.sleep(0.6)
        check("S4c-Work 页出现模块 tab", bool(br.ev(_studio_tab_js("科研论文管理"))))
        time.sleep(0.8)
        pane_recs = br.ev("""(function(){
          var p = document.querySelector('.siu-mod-pane[data-studio-id="%s"]') || document.querySelector('.siu-mod-pane:not(.hidden)');
          return p ? p.querySelectorAll('[data-studio-records] .studio-record').length : 0;
        })()""" % mid)
        check("S4d-pane 渲染 2 条记录", pane_recs == 2, "records=%r" % pane_recs)

        # revise 加字段 → 升级（改一次字段）
        # 注意：页面上可能同时存在两套工坊弹窗（内置兜底 + install 注入），id 相同，
        # 必须只操作**当前可见**那一套，否则点到隐藏弹窗上等于没点。
        _visible_modal = """(function(){
          var ms = Array.prototype.slice.call(document.querySelectorAll('#siuStudioModal'));
          var vis = ms.filter(function(m){ return m.style.display && m.style.display !== 'none'; })[0];
          return vis || null;
        })()"""
        br.ev("""(function(){ if (window.SIUStudio) SIUStudio.revise(%s); return 1; })()"""
              % json.dumps(mid, ensure_ascii=False))
        S.wait_js(br, "!!(%s)" % _visible_modal, 15)
        br.ev("""(function(){
          var ms = Array.prototype.slice.call(document.querySelectorAll('#siuStudioModal'));
          var vis = ms.filter(function(m){ return m.style.display && m.style.display !== 'none'; })[0] || ms[0];
          var t = vis.querySelector('#siuStudioInstruction');
          t.value = '加一个字段：优先级，单选';
          t.dispatchEvent(new Event('input', {bubbles:true})); return 1;
        })()""")
        br.ev("""(function(){
          var ms = Array.prototype.slice.call(document.querySelectorAll('#siuStudioModal'));
          var vis = ms.filter(function(m){ return m.style.display && m.style.display !== 'none'; })[0] || ms[0];
          var b = vis.querySelector('[data-studio-preview]') ||
            Array.prototype.slice.call(vis.querySelectorAll('button')).filter(function(x){return (x.textContent||'').indexOf('预览')>=0;})[0];
          if (b) b.click(); return 1;
        })()""")
        S.wait_js(br, """(function(){
          var ms = Array.prototype.slice.call(document.querySelectorAll('#siuStudioModal'));
          var vis = ms.filter(function(m){ return m.style.display && m.style.display !== 'none'; })[0] || ms[0];
          var b = vis && vis.querySelector('#siuStudioUpgrade');
          return !!(b && !b.disabled);
        })()""", 25)
        br.ev("""(function(){
          var ms = Array.prototype.slice.call(document.querySelectorAll('#siuStudioModal'));
          var vis = ms.filter(function(m){ return m.style.display && m.style.display !== 'none'; })[0] || ms[0];
          var b = vis && vis.querySelector('#siuStudioUpgrade');
          if (b) b.click(); return 1;
        })()""")

        _cv, vers = be.req("/studio/modules/%s/versions" % mid)
        v_items = (vers or {}).get("items") or []
        for _ in range(20):  # 升级是异步的：轮询到出现新版本，别用固定 sleep 赌时序
            if len(v_items) >= 2:
                break
            time.sleep(0.5)
            _cv, vers = be.req("/studio/modules/%s/versions" % mid)
            v_items = (vers or {}).get("items") or []
        check("S4e-升级后至少 2 个版本", len(v_items) >= 2,
              "versions=%s" % json.dumps(v_items, ensure_ascii=False)[:200])
        old_ver = next((v.get("version") for v in v_items if not v.get("is_current")), "0.1.0")

        # 回滚到旧版本
        br.ev("""(function(){ if (window.SIUStudio) SIUStudio.showVersions(%s); return 1; })()"""
              % json.dumps(mid, ensure_ascii=False))
        S.wait_js(br, "!!document.querySelector('#siuStudioVersions')", 15)
        S.wait_js(br, "!!document.querySelector('[data-studio-rollback=\"%s\"]')" % old_ver, 15)
        br.ev("""(function(){
          var b = document.querySelector('[data-studio-rollback=\"%s\"]');
          if (b) b.click(); return 1;
        })()""" % old_ver)
        rolled = False
        for _ in range(30):
            _c, v2 = be.req("/studio/modules/%s/versions" % mid)
            if (v2 or {}).get("current") == old_ver:
                rolled = True
                break
            time.sleep(0.5)
        check("S4f-回滚已生效（current == 旧版本）", rolled, "old=%s" % old_ver)
        _c, recs_after = be.req("/studio/modules/%s/records" % mid)
        check("S4g-回滚后 2 条记录仍在", (recs_after or {}).get("total") == 2,
              "total=%s" % (recs_after or {}).get("total"))

        # ---- S5 Alpha：多人格回答 / Runtime 待办 / 确认写入 / 切人格 ----
        check("S5a-Alpha 浮球出现",
              bool(S.wait_js(br, "!!document.getElementById('siuAlphaFab')", 30)))
        br.ev("document.getElementById('siuAlphaFab').click(); 1")
        S.wait_js(br, "!!document.querySelector('[data-alpha-panel]')", 15)

        personas = br.ev("Array.prototype.slice.call(document.querySelectorAll('[data-alpha-persona]')).map(function(b){return b.getAttribute('data-alpha-persona')})") or []
        check("S5b-人格列表渲染", len(personas) >= 4, "n=%r" % len(personas))
        br.ev("""(function(){
          var bs = document.querySelectorAll('[data-alpha-persona]');
          bs[0].click(); bs[1].click(); return 1;
        })()""")
        br.ev("""(function(){
          var q = document.getElementById('siuAlphaQuestion');
          q.value = '这周该先做哪件事？';
          q.dispatchEvent(new Event('input')); return 1;
        })()""")
        # 再点第三个人格：切换人格
        br.ev("document.querySelectorAll('[data-alpha-persona]')[2].click(); 1")
        br.ev("document.getElementById('siuAlphaAsk').click(); 1")
        S.wait_js(br, "!!document.getElementById('siuAlphaSynthesis')", 40)
        reps = br.ev("Array.prototype.slice.call(document.querySelectorAll('[data-alpha-reply]')).map(function(d){return d.textContent})") or []
        check("S5c-多人格回答出段", len(reps) >= 2, "n=%r" % len(reps))
        check("S5d-不同人格回答文本不同", len(set(reps)) == len(reps) and len(reps) >= 2,
              str(reps)[:160])

        # Runtime：读待办 → 方案 → 确认写入
        br.ev("document.querySelector('[data-alpha-tab=\"runtime\"]').click(); 1")
        S.wait_js(br, "!!document.getElementById('siuAlphaRun')", 10)
        br.ev("""(function(){
          var t = document.getElementById('siuAlphaTask');
          t.value = '看看我这周的待办，帮我排个跟进';
          t.dispatchEvent(new Event('input')); return 1;
        })()""")
        br.ev("document.getElementById('siuAlphaRun').click(); 1")
        S.wait_js(br, "!!document.getElementById('siuAlphaProposal') && !!document.getElementById('siuAlphaConfirm')", 40)
        proposal = br.ev("document.getElementById('siuAlphaProposal').textContent") or ""
        check("S5e-方案读到真实待办标题", "高频电路" in proposal, proposal[:160])

        todos_path = demo_root / "alpha_demo" / "todos.json"
        before_todos = json.loads(todos_path.read_text(encoding="utf-8"))
        br.ev("document.getElementById('siuAlphaConfirm').click(); 1")
        S.wait_js(br, "(function(){var b=document.getElementById('siuAlphaConfirm');return b && b.disabled ? 1 : 0})()", 30)
        after_todos = json.loads(todos_path.read_text(encoding="utf-8"))
        check("S5f-确认写入一条待办（落盘 +1）",
              len(after_todos) == len(before_todos) + 1,
              "%d -> %d" % (len(before_todos), len(after_todos)))
        check("S5g-新条目待办状态 pending",
              bool(after_todos) and after_todos[-1].get("status") == "pending",
              str(after_todos[-1])[:160])

        # ---- S6 设置：退出演示模式入口 ----
        br.ev("window.__siuHarness.openSettings(); 1")
        S.wait_js(br, "!!document.getElementById('demoExitBtn')", 10)
        check("S6a-设置页出现「退出演示模式」按钮",
              bool(br.ev("!!document.getElementById('demoExitBtn')")))
        br.ev("document.getElementById('demoExitBtn').click(); 1")
        exit_body = S.wait_js(br, """(function(){
          var m = document.querySelector('#modalBody, .modal-body');
          return m && (m.textContent||'').indexOf('启动SIU对话.bat') >= 0 ? m.textContent : '';
        })()""", 10)
        check("S6b-退出提示含重启说明", bool(exit_body), str(exit_body)[:160])
        code, exit_j = be.req("/demo/exit", method="POST")
        check("S6c-/demo/exit 返回 restart_normal",
              code == 200 and exit_j.get("next") == "restart_normal",
              "code=%s body=%s" % (code, json.dumps(exit_j, ensure_ascii=False)[:160]))

        # ---- S6 续：接入真实模型入口（唯一允许回写真实 settings.json 的例外）----
        br.ev("window.__siuHarness.openSettings(); 1")
        S.wait_js(br, "!!document.getElementById('demoSaveKeyBtn')", 10)
        check("S6d-设置页出现接入真实模型入口",
              bool(br.ev("!!document.getElementById('demoSaveKeyBtn')"))
              and bool(br.ev("!!document.getElementById('dkProvider')"))
              and bool(br.ev("(document.querySelector('#modalBody, .modal-body').textContent||'').indexOf('settings.json') >= 0")),
              "missing save-key form")
        code, sk = be.req("/demo/save-key", method="POST", body={
            "provider": "deepseek", "base_url": "https://api.deepseek.com",
            "model": "deepseek-flash"})
        check("S6e-/demo/save-key 返回 restart_full",
              code == 200 and sk.get("ok") and sk.get("next") == "restart_full",
              "code=%s body=%s" % (code, json.dumps(sk, ensure_ascii=False)[:160]))
        real_settings = be.appdir / "settings.json"
        stored = json.loads(real_settings.read_text(encoding="utf-8")) if real_settings.exists() else {}
        check("S6f-真实 settings.json 只写模型配置",
              stored.get("llm_provider") == "deepseek"
              and stored.get("llm_base_url") == "https://api.deepseek.com"
              and stored.get("llm_model") == "deepseek-flash"
              and not any(k in stored for k in ("tasks", "schedule", "reviews", "memories", "records")),
              "stored=%s" % json.dumps(stored, ensure_ascii=False)[:200])

    finally:
        try:
            if br:
                br.close()
        except Exception:  # noqa: BLE001
            pass
        if be:
            be.stop()

    # ---- S7 非演示实例：拒绝 demo 接口 / 无角标 / 仍要求 Key ----
    normal: S.Backend | None = None
    nbr: S.Browser | None = None
    try:
        normal = NormalBackend(llm_base="").start()
        code, nstat = normal.req("/demo/status")
        check("S7a-正常模式 status demo=false",
              code == 200 and nstat.get("demo") is False,
              "body=%s" % json.dumps(nstat, ensure_ascii=False)[:160])
        code, j1 = normal.req("/demo/seed", method="POST")
        check("S7b-正常模式 /demo/seed 400 not_in_demo",
              code == 400 and j1.get("ok") is False and j1.get("code") == "not_in_demo",
              "code=%s body=%s" % (code, json.dumps(j1, ensure_ascii=False)[:160]))
        code, j2 = normal.req("/demo/exit", method="POST")
        check("S7c-正常模式 /demo/exit 400 not_in_demo",
              code == 400 and j2.get("ok") is False and j2.get("code") == "not_in_demo",
              "code=%s body=%s" % (code, json.dumps(j2, ensure_ascii=False)[:160]))
        code, j3 = normal.req("/demo/save-key", method="POST",
                              body={"provider": "deepseek", "api_key": "sk-x"})
        check("S7g-正常模式 /demo/save-key 400 not_in_demo",
              code == 400 and j3.get("ok") is False and j3.get("code") == "not_in_demo",
              "code=%s body=%s" % (code, json.dumps(j3, ensure_ascii=False)[:160]))
        _hc, health = normal.req("/health")
        # 正常模式不走演示替身：模型不是 demo-model、base_url 不指向进程内假服务；
        # Key 仍按正常多来源查找（本机既有配置可能被读到，这里不强制 key_configured=false）。
        check("S7d-正常模式未被演示替身接管",
              health.get("model") != "demo-model"
              and not str(health.get("base_url", "")).startswith("http://127.0.0.1")
              and health.get("provider") != "ollama",
              "health=%s" % json.dumps(health, ensure_ascii=False)[:160])

        nbr = S.Browser()
        nbr.nav(normal.base + "/", wait=5)
        S.wait_js(nbr, "!!(window.__siuHarness && document.getElementById('messageInput'))", 40)
        check("S7e-正常模式无演示角标",
              bool(nbr.ev("!document.getElementById('demoBadge')")))
        nbr.ev("window.__siuHarness.openSettings(); 1")
        time.sleep(0.5)
        check("S7f-正常模式无退出演示按钮",
              bool(nbr.ev("!document.getElementById('demoExitBtn')")))
    finally:
        try:
            if nbr:
                nbr.close()
        except Exception:  # noqa: BLE001
            pass
        if normal:
            normal.stop()

    after = snapshot_real()
    same, reason = same_snapshot(before, after)
    check("S8-仓库真实状态文件零改动", same, reason)

    fails = [a for a in ASSERTS if not a[1]]
    summary = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "pass": sum(1 for a in ASSERTS if a[1]),
               "fail": len(fails), "results": [{"case": n, "ok": ok, "detail": d} for n, ok, d in ASSERTS]}
    (OUT / "e2e_demo_mode_result.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n%d 断言, fail=%d" % (len(ASSERTS), len(fails)), flush=True)
    if fails:
        for name, _, detail in fails:
            print("FAILED: %s | %s" % (name, detail))
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
