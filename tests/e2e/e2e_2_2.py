# -*- coding: utf-8 -*-
"""SIU 2.2 真实 Chromium E2E：主动理解闭环。

流程：合成记忆 → 队列自动分析 → 模型问题卡片（依据/来源/反馈）
→ 回答 → 结构化提取 → 画像/记忆更新 → 画像面板展示新理解。
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mock_llm_server import MockLLM  # noqa: E402
from siu_e2e_support import Backend, Browser, wait_js  # noqa: E402

HERE = Path(__file__).resolve().parent
OUT = HERE / "e2e_logs"
OUT.mkdir(exist_ok=True)
RESULTS = []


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


def page_ready(b, url):
    b.nav(url, wait=4)
    assert wait_js(b, "!!(window.__siuHarness && document.getElementById('messageInput'))", 40), "page not ready"


def nav(b, view):
    b.ev("(function(){var x=document.querySelector('[data-view=\"%s\"]');if(x)x.click();return !!x;})()" % view)
    time.sleep(0.8)


def set_reply(llm, obj):
    raw = json.dumps({"reply": obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)}).encode()
    req = urllib.request.Request(llm.base_url + "/__config", data=raw,
                                 headers={"Content-Type": "application/json"}, method="POST")
    urllib.request.urlopen(req, timeout=5).read()


def main():
    llm = MockLLM(reply="{}", host="127.0.0.1").start()
    be = None
    br = None
    try:
        be = Backend(llm.base_url + "/v1").start()
        print("backend", be.base, "appdir", be.appdir, flush=True)
        ids = []
        for content in ("世界模型论文一：视频预测与规划",
                        "世界模型论文二：机器人导航评测",
                        "世界模型综述整理：训练目标对比"):
            code, j = be.req("/memory/add", "POST", {
                "content": content, "memory_type": "semantic", "importance": 0.8,
                "sensitivity": "normal", "source": "manual",
                "structured": {"entities": ["世界模型"]}})
            assert code == 200, j
            ids.append(j["memory"]["memory_id"])
        be.req("/proactive/settings", "POST", {
            "enabled": True, "paused": False, "quiet_start": "00:00",
            "quiet_end": "00:00", "max_per_day": 10,
            "allow_topics": [], "block_topics": []})
        be.req("/understanding/settings", "POST", {
            "mode": "llm", "daily_llm_calls": 20, "max_questions_per_run": 2,
            "cooldown_minutes": 0, "auto_save": True, "require_confirm": False,
            "allow_followup": False, "feedback_learning": True})
        question = {"questions": [{
            "question": "最近你连续记录世界模型，这是阶段性探索还是长期方向？",
            "topic": "世界模型", "gap_type": "changing",
            "why": "近两周世界模型记录明显集中，此前没有这个主题",
            "expected_update": {"dimension": "interest_long", "key": "research_direction"},
            "evidence_ids": ids, "sensitivity": "normal", "follow_up_allowed": False,
        }]}
        set_reply(llm, question)

        br = Browser()
        page_ready(br, be.base + "/")
        nav(br, "proactive")
        card_ready = wait_js(br, "!!document.querySelector('#proactiveUnderstandingHost .siu-section')", 20)
        ok("E01-主动理解概览可见", card_ready, "概览区域渲染", card_ready,
           br.ev("(document.querySelector('#proactiveUnderstandingHost')||{}).textContent||''")[:200])
        q_ready = poll(lambda: br.ev("(function(){var a=[].slice.call(document.querySelectorAll('#proactiveQueueHost [data-qid]'));var c=a.filter(function(x){return x.textContent.indexOf('世界模型')>=0;})[0];return c?c.textContent:'';})()"))
        ok("E02-模型问题卡片出现", bool(q_ready) and "世界模型" in str(q_ready),
           "卡片包含模型生成的问题", str(q_ready)[:200])
        ok("E03-展示提问依据与来源", "为什么问" in str(q_ready) and "查看提问依据" in str(q_ready)
           and "模型生成" in str(q_ready), "why/证据/生成来源均可见", str(q_ready)[:260])
        qid = br.ev("(function(){var a=[].slice.call(document.querySelectorAll('#proactiveQueueHost [data-qid]'));var c=a.filter(function(x){return x.textContent.indexOf('世界模型')>=0;})[0];return c?c.getAttribute('data-qid'):'';})()")
        ok("E04-问题是模型生成", "模型生成" in str(q_ready), "generated_by=llm 徽标", str(q_ready)[:200])

        # 反馈按钮：有帮助
        br.ev("(function(){var c=document.querySelector('[data-qid=\"%s\"]');var b=c&&c.querySelector('[data-pact=\"pa-feedback\"][data-verdict=\"helpful\"]');if(b)b.click();return !!b;})()" % qid)
        fb = poll(lambda: (be.req("/understanding/state")[1].get("feedback") or {}).get("stats", {}).get("世界模型", {}).get("helpful"))
        ok("E05-反馈写入并影响策略", fb == 1, "feedback helpful=1", fb)

        # 回答 → 结构化提取
        extraction = {
            "memory_candidates": [{
                "type": "semantic", "content": "近期在探索世界模型与社会导航结合",
                "explicit": True, "confidence": 0.7, "sensitivity": "normal"}],
            "profile_candidates": [{
                "dimension": "interest_long", "key": "research_direction",
                "value": "探索世界模型与社会导航结合", "explicit": True,
                "confidence": 0.7, "confirmed": False}],
            "resolved_gaps": [], "remaining_gaps": [], "conflicts": [],
            "follow_up_candidate": None,
        }
        set_reply(llm, extraction)
        # 反馈后卡片会重新加载，必须等目标卡片回来再填写，否则点的是已卸载的 DOM。
        wait_js(br, "!!document.querySelector('[data-qid=\"%s\"] textarea')" % qid, 15)
        time.sleep(1.5)  # 等 feedback 触发的队列重载彻底结束
        br.ev("(function(){var c=document.querySelector('[data-qid=\"%s\"] textarea');if(c){c.value='还没有完全确定，最近主要是想看看能不能和社会导航结合';c.dispatchEvent(new Event('input',{bubbles:true}));}return !!c;})()" % qid)
        br.ev("(function(){var b=document.querySelector('[data-qid=\"%s\"] [data-pact=\"pa-answer\"]');if(b){b.click();return true;}return false;})()" % qid)
        poll(lambda: any(x.get("id") == qid for x in (be.req("/proactive/queue")[1].get("answered") or [])))
        state = poll(lambda: (lambda j: j if any((x.get("value") or "").find("社会导航") >= 0
                                                  for x in ((j.get("understanding") or {}).get("recent", [])
                                                            + (j.get("understanding") or {}).get("uncertain", []))) else None)(be.req("/understanding/state")[1]))
        hit = ((state or {}).get("understanding", {}).get("recent", [])
               + (state or {}).get("understanding", {}).get("uncertain", []))
        ok("E06-回答提取为结构化理解", bool(state) and any("社会导航" in (x.get("value") or "") for x in hit),
           "recent/uncertain 包含新理解", json.dumps(hit[:1], ensure_ascii=False)[:260])

        nav(br, "profile")
        prof = poll(lambda: br.ev("(document.querySelector('#profileUnderstandingHost')||{}).textContent||''"))
        ok("E07-画像页展示最近理解", "SIU 最近对你的理解" in str(prof) and "世界模型" in str(prof),
           "最近新增/待确认区块可见", str(prof)[:300])

        # 回答历史与缺口持久化
        st = be.req("/understanding/state")[1]
        ok("E08-缺口/回答持久化", bool(st.get("gaps")) and bool(
            (st.get("understanding", {}).get("recent") or [])
            or (st.get("understanding", {}).get("uncertain") or [])),
           "state 有 gaps 与 recent", json.dumps(st.get("gaps", [])[:1], ensure_ascii=False)[:200])

        shot = br.send("Page.captureScreenshot", {"format": "png"}).get("data")
        if shot:
            import base64
            (OUT / "e2e_2_2_profile.png").write_bytes(base64.b64decode(shot))
        summary = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "results": RESULTS,
                   "pass": sum(1 for r in RESULTS if r["verdict"] == "PASS"),
                   "fail": sum(1 for r in RESULTS if r["verdict"] != "PASS")}
        (OUT / "e2e_2_2_result.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print("E2E_RESULT", json.dumps(RESULTS, ensure_ascii=False), flush=True)
        return 0 if summary["fail"] == 0 else 1
    finally:
        try:
            if br:
                br.close()
        except Exception:  # noqa: BLE001
            pass
        if be:
            be.stop()
        llm.stop()


if __name__ == "__main__":
    sys.exit(main())
