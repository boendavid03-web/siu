# -*- coding: utf-8 -*-
"""Alpha 面板真实浏览器 E2E（Demo C）：浮球 → 多人格问答 → 执行 → 确认写入。

真实 Chrome + 真实 DOM 点击 + 真实 fetch + 真实后端（隔离 appdir、假模型）。
不碰 127.0.0.1:8787 与真实数据目录；所有数据写在临时 appdir/alpha_demo。

跑法：
    python tests/e2e/e2e_alpha_panel.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import siu_e2e_support as S  # noqa: E402

ASSERTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    ASSERTS.append((name, bool(ok), detail))
    print(("  PASS " if ok else "  FAIL ") + name + ("" if ok or not detail else " | " + str(detail)[:300]))
    return bool(ok)


def main() -> int:
    backend = S.Backend(llm_base="http://127.0.0.1:9/never")  # 假模型在进程内，不走网络
    backend.start()
    browser = S.Browser()
    try:
        browser.nav(backend.base + "/", wait=6)
        # 单用户模式应自动进入主页面（等价于本机 owner 已登录）
        check("页面可加载且无 401 挡板",
              bool(S.wait_js(browser, "!!document.getElementById('siuAlphaFab') || !document.querySelector('.auth-gate, #authGate')", timeout=30)))

        # 浮球出现并点击
        check("浮球出现", bool(S.wait_js(browser, "!!document.getElementById('siuAlphaFab')", timeout=30)))
        browser.ev("document.getElementById('siuAlphaFab').click(); 1")
        check("面板打开", bool(S.wait_js(browser, "!!document.querySelector('[data-alpha-panel]')", timeout=15)))

        # 人格列表从后端拉取（16 个）
        n = S.wait_js(browser, "document.querySelectorAll('[data-alpha-persona]').length", timeout=30)
        check("人格列表渲染 16 项", n == 16, "got=%r" % (n,))

        # 真点击两个人格
        ids = browser.ev("Array.prototype.slice.call(document.querySelectorAll('[data-alpha-persona]')).slice(0,2).map(function(b){return b.getAttribute('data-alpha-persona')})")
        browser.ev("""(function(){
          var bs = document.querySelectorAll('[data-alpha-persona]');
          bs[0].click(); bs[1].click(); return 1;})()""")
        picked = browser.ev("Array.prototype.slice.call(document.querySelectorAll('[data-alpha-persona]')).filter(function(b){return b.style.borderColor && b.style.borderColor.indexOf('122')>=0}).length")
        check("两个人格被选中（视觉态变化）", picked == 2, "picked=%r" % (picked,))

        # 关键回归：选完人格后再输入问题，问题不能被重绘吞掉
        browser.ev("""(function(){
          var q=document.getElementById('siuAlphaQuestion'); q.value='这周该先做哪件事？';
          q.dispatchEvent(new Event('input')); return 1;})()""")
        browser.ev("document.querySelectorAll('[data-alpha-persona]')[2].click(); 1")
        kept = browser.ev("document.getElementById('siuAlphaQuestion').value")
        check("选人格不丢已输入问题", kept == "这周该先做哪件事？", "got=%r" % (kept,))

        # 让选中的角色回答（真实 fetch → 后端假模型）
        browser.ev("document.getElementById('siuAlphaAsk').click(); 1")
        ok = S.wait_js(browser, "!!document.getElementById('siuAlphaSynthesis')", timeout=40)
        check("两段回答 + 综合段渲染", bool(ok))
        reps = browser.ev("Array.prototype.slice.call(document.querySelectorAll('[data-alpha-reply]')).map(function(d){return d.textContent})") or []
        check("回答段数=选中的 3 个角色", len(reps) == 3, "n=%r" % (len(reps),))
        check("不同人格回答文本不同", len(set(reps)) == len(reps), str(reps)[:200])
        synth = browser.ev("(document.getElementById('siuAlphaSynthesis')||{}).textContent||''") or ""
        check("综合段引用两方要点", "综合" in synth and ("框架" in synth or "拆解" in synth), synth[:120])

        # 切 Tab 后结果不丢（重绘回归）
        browser.ev("document.querySelector('[data-alpha-tab=\"runtime\"]').click(); 1")
        S.wait_js(browser, "!!document.getElementById('siuAlphaRun')", timeout=10)
        browser.ev("document.querySelector('[data-alpha-tab=\"persona\"]').click(); 1")
        check("切 Tab 回来结果仍在", bool(S.wait_js(browser, "!!document.getElementById('siuAlphaSynthesis')", timeout=10)))

        # 执行 Tab：读待办 → 方案 → 确认写入
        browser.ev("document.querySelector('[data-alpha-tab=\"runtime\"]').click(); 1")
        S.wait_js(browser, "!!document.getElementById('siuAlphaRun')", timeout=10)
        browser.ev("""(function(){
          var t=document.getElementById('siuAlphaTask'); t.value='看看我这周的待办，帮我排个跟进';
          t.dispatchEvent(new Event('input')); return 1;})()""")
        browser.ev("document.getElementById('siuAlphaRun').click(); 1")
        check("方案与确认按钮出现", bool(S.wait_js(browser, "!!document.getElementById('siuAlphaProposal') && !!document.getElementById('siuAlphaConfirm')", timeout=40)))
        proposal = browser.ev("document.getElementById('siuAlphaProposal').textContent") or ""
        check("方案里列出真实待办标题", "高频电路实验报告" in proposal, proposal[:200])
        check("方案里不含 Python 字典残渣", "{'title'" not in proposal and '"title"' not in proposal, proposal[:200])

        todos_path = backend.appdir / "alpha_demo" / "todos.json"
        before = json.loads(todos_path.read_text(encoding="utf-8"))
        browser.ev("document.getElementById('siuAlphaConfirm').click(); 1")
        wrote = S.wait_js(browser, "(function(){var b=document.getElementById('siuAlphaConfirm');return b && b.disabled ? 1 : 0})()", timeout=30)
        check("确认按钮变已写入", bool(wrote))
        after = json.loads(todos_path.read_text(encoding="utf-8"))
        check("真实落盘 +1 条", len(after) == len(before) + 1, "%d -> %d" % (len(before), len(after)))
        check("新条目内容正确",
              bool(after) and str(after[-1].get("title", "")).startswith("跟进：") and after[-1].get("status") == "pending",
              str(after[-1])[:200])
    finally:
        try:
            browser.close()
        finally:
            backend.stop()

    fails = [a for a in ASSERTS if not a[1]]
    print("\n%d 断言, fail=%d" % (len(ASSERTS), len(fails)))
    if fails:
        for name, _, detail in fails:
            print("FAILED: %s | %s" % (name, detail))
        print("--- backend log tail ---")
        print(backend.log.read_text(encoding="utf-8", errors="replace")[-3000:])
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
