# -*- coding: utf-8 -*-
"""SIU 2.1 前端 E2E（真实 Chromium + 真实本地代理 + 假模型）。

覆盖：记忆参与/恢复、重启持久化、隐私配置持久化、画像否认/禁止推断、
主动提问静音/永久静音/解除、context chip、memory_types / use_memory 出站验证。

所有断言来自真实 DOM 与真实 HTTP 请求；假模型只负责捕获出站请求正文。
"""
from __future__ import annotations

import json
import sys
import time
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


JS_HELPERS = r"""
window.__t = {
  nav: function (v) { var b = document.querySelector('[data-view="' + v + '"]'); if (b) { b.click(); return true; } return false; },
  text: function (sel) { var e = document.querySelector(sel); return e ? e.textContent : ''; },
  click: function (sel) { var e = document.querySelector(sel); if (!e) return false; e.click(); return true; },
  count: function (sel) { return document.querySelectorAll(sel).length; }
};
"""

JS_ENSURE = r"""
(function () {
  if (!window.__t) {
    window.__t = {
      nav: function (v) { var b = document.querySelector('[data-view="' + v + '"]'); if (b) { b.click(); return true; } return false; },
      text: function (sel) { var e = document.querySelector(sel); return e ? e.textContent : ''; },
      click: function (sel) { var e = document.querySelector(sel); if (!e) return false; e.click(); return true; },
      count: function (sel) { return document.querySelectorAll(sel).length; }
    };
  }
  return true;
})()
"""


def page_ready(b: Browser, url: str):
    b.nav(url, wait=4)
    assert wait_js(b, "!!(window.__siuHarness && document.getElementById('messageInput'))", 40), "page not ready"
    b.ev(JS_HELPERS)


def nav(b: Browser, view: str):
    b.ev(JS_ENSURE)
    b.ev("window.__t.nav('%s')" % view)
    time.sleep(0.6)


def poll(fn, timeout=12.0, interval=0.4):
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


def main():
    be = None
    llm = None
    a = None
    b2 = None
    try:
        llm = MockLLM(reply="收到，我记下了").start()
        be = Backend(llm.base_url + "/v1").start()
        url = be.base + "/"
        print("backend", be.base, "appdir", be.appdir, flush=True)

        # ---- 合成数据（明确标记，不含任何真实用户信息）----
        m_goal = be.req("/memory/add", "POST", {"content": "E2E合成：我周末在准备 CVPR 2027 投稿",
                                                "memory_type": "goal", "importance": 0.9,
                                                "sensitivity": "normal", "source": "manual"})[1]["memory"]["memory_id"]
        m_sem = be.req("/memory/add", "POST", {"content": "E2E合成：我对花生过敏，点餐要避开",
                                               "memory_type": "semantic", "importance": 0.9,
                                               "sensitivity": "sensitive", "source": "manual"})[1]["memory"]["memory_id"]
        m_pref = be.req("/memory/add", "POST", {"content": "E2E合成：我偏好先讲底层原理再给结论",
                                               "memory_type": "preference", "importance": 0.8,
                                               "sensitivity": "normal", "source": "manual"})[1]["memory"]["memory_id"]
        m_epi = be.req("/memory/add", "POST", {"content": "E2E合成：我参加过机器人大赛并负责导航",
                                              "memory_type": "episodic", "importance": 0.7,
                                              "sensitivity": "normal", "source": "manual"})[1]["memory"]["memory_id"]
        # 主动提问：关掉静默时段，确保策略可判定为 ok
        be.req("/proactive/settings", "POST", {"enabled": True, "paused": False,
                                               "quiet_start": "00:00", "quiet_end": "00:00",
                                               "max_per_day": 5, "allow_topics": [], "block_topics": []})
        be.req("/proactive/queue")

        a = Browser()
        page_ready(a, url)

        # ================= T01 禁止参与不改变生命周期 =================
        nav(a, "memory")
        found = wait_js(a, "!!document.querySelector('[data-mid=\"%s\"]')" % m_goal, 20)
        card_text = a.ev("window.__t.text('[data-mid=\"%s\"]')" % m_goal)
        ok("T01a-记忆页可见", bool(found) and "使用中" in card_text, "active 记忆出现在记忆页",
           card_text[:120], "data-mid=" + m_goal)

        nav(a, "privacy")
        wait_js(a, "!!document.querySelector('[data-mem-usage-id=\"%s\"]')" % m_goal, 20)
        pre = a.ev("window.__t.text('[data-mem-usage-id=\"%s\"]')" % m_goal)
        a.ev("window.__t.click('[data-mem-usage-id=\"%s\"] [data-pact=\"pv-usage\"]')" % m_goal)
        lst = poll(lambda: [m for m in be.req("/memory/list?status=active&limit=50")[1]["items"]
                            if m["memory_id"] == m_goal and m.get("usage_enabled") is False
                            and m.get("status") == "active"] or None)
        usage_off = bool(lst)
        ok("T01b-禁止参与走/memory/usage", usage_off,
           "status=active 且 usage_enabled=false（不再软删除）", json.dumps(lst[0], ensure_ascii=False)[:200] if lst else "none")
        dom_off = wait_js(a, "window.__t.text('[data-mem-usage-id=\"%s\"]').indexOf('不参与模型') >= 0" % m_goal, 10)
        ok("T01c-隐私面板标注不参与", bool(dom_off), "卡片出现『不参与模型』", a.ev("window.__t.text('[data-mem-usage-id=\"%s\"]')" % m_goal)[:120])
        nav(a, "memory")
        still = wait_js(a, "!!document.querySelector('[data-mid=\"%s\"]') && window.__t.text('[data-mid=\"%s\"]').indexOf('禁止参与') >= 0" % (m_goal, m_goal), 15)
        ok("T01d-禁止后记忆仍在管理面板", bool(still), "记忆页仍可见并标注『禁止参与』",
           a.ev("window.__t.text('[data-mid=\"%s\"]')" % m_goal)[:120])

        # ================= T02 恢复参与 =================
        nav(a, "privacy")
        wait_js(a, "!!document.querySelector('[data-mem-usage-id=\"%s\"] [data-pact=\"pv-usage\"]')" % m_goal, 15)
        a.ev("window.__t.click('[data-mem-usage-id=\"%s\"] [data-pact=\"pv-usage\"]')" % m_goal)
        lst2 = poll(lambda: [m for m in be.req("/memory/list?status=active&limit=50")[1]["items"]
                             if m["memory_id"] == m_goal and m.get("usage_enabled") is True
                             and m.get("status") == "active"] or None)
        ok("T02-恢复参与持久化", bool(lst2),
           "usage_enabled=true 且 status 仍 active，ID 不变",
           json.dumps(lst2[0], ensure_ascii=False)[:200] if lst2 else "none")

        # ================= T03 重启后端后仍生效 =================
        be.req("/memory/usage", "POST", {"memory_id": m_goal, "enabled": False})
        be.restart()
        lst3 = be.req("/memory/list?status=active&limit=50")[1]["items"]
        item3 = [m for m in lst3 if m["memory_id"] == m_goal]
        ok("T03-重启后禁止参与不丢失", bool(item3 and item3[0].get("usage_enabled") is False and item3[0].get("status") == "active"),
           "重启后 usage_enabled=false / status=active", json.dumps(item3[0], ensure_ascii=False)[:200] if item3 else "none")
        page_ready(a, url)
        nav(a, "privacy")
        dom3 = wait_js(a, "window.__t.text('[data-mem-usage-id=\"%s\"]').indexOf('不参与模型') >= 0" % m_goal, 20)
        ok("T03b-重启后界面一致", bool(dom3), "隐私面板仍显示不参与",
           a.ev("window.__t.text('[data-mem-usage-id=\"%s\"]')" % m_goal)[:120])
        a.ev("window.__t.click('[data-mem-usage-id=\"%s\"] [data-pact=\"pv-usage\"]')" % m_goal)  # 恢复，供后续使用

        # ================= T04 清 localStorage 后隐私配置仍有效 =================
        nav(a, "privacy")
        wait_js(a, "!!document.querySelector('[data-pact=\"pv-pause\"]')", 15)
        a.ev("window.__t.click('[data-pact=\"pv-pause\"]')")
        srv = poll(lambda: (be.req("/privacy/settings")[1]["settings"]["allow_memory"] is False) or None)
        a.ev("localStorage.clear()")
        page_ready(a, url)
        nav(a, "privacy")
        st4 = a.ev("JSON.stringify({prv: window.__siuHarness.getPrivacy(), srv: window.__siuHarness.getPrivacyServer()})")
        j4 = json.loads(st4)
        paused_on = wait_js(a, "document.querySelector('[data-pact=\"pv-pause\"]').classList.contains('on')", 15)
        ok("T04-清localStorage后暂停仍生效", bool(srv) and j4["prv"].get("paused") is True and j4["srv"].get("loaded") is True and bool(paused_on),
           "后端 allow_memory=false；清空 localStorage 后页面仍显示暂停",
           st4[:300])
        # 恢复个人上下文，避免影响后续
        a.ev("window.__t.click('[data-pact=\"pv-pause\"]')")
        poll(lambda: be.req("/privacy/settings")[1]["settings"]["allow_memory"] is True)

        # ================= T05 画像否认不复活 =================
        nav(a, "profile")
        wait_js(a, "!!document.querySelector('article[data-eid][data-pstate=\"inferred\"]')", 25)
        eid = a.ev("(document.querySelector('article[data-eid][data-pstate=\"inferred\"]')||{}).getAttribute ? document.querySelector('article[data-eid][data-pstate=\"inferred\"]').getAttribute('data-eid') : ''")
        val = a.ev("window.__t.text('article[data-eid=\"%s\"] .siu-profile-value')" % eid)
        ok("T05a-找到推断条目", bool(eid), "存在 inferred 画像", (eid or "") + " | " + (val or "")[:60])
        a.ev("window.__t.click('article[data-eid=\"%s\"] [data-pact=\"pf-deny\"]')" % eid)
        snap = poll(lambda: be.req("/profile/snapshot")[1] if be.req("/profile/snapshot")[1].get("denied") else None)
        denied = (snap or {}).get("denied") or []
        same_active = []
        for dim, arr in ((snap or {}).get("dimensions") or {}).items():
            for e in arr:
                if e.get("value") == val or e.get("key") == val:
                    same_active.append(e)
        ok("T05b-否认后不再以 active 复活", bool(denied) and not same_active,
           "denied 分组非空，同 key 无 active 条目",
           json.dumps({"denied_n": len(denied), "same_active": len(same_active)}, ensure_ascii=False))

        a.reload(wait=4)
        nav(a, "profile")
        d1 = wait_js(a, "document.querySelectorAll('.siu-dim-group[data-pstate=\"denied\"] article[data-eid]').length", 20)
        a.reload(wait=4)
        nav(a, "profile")
        d2 = wait_js(a, "document.querySelectorAll('.siu-dim-group[data-pstate=\"denied\"] article[data-eid]').length", 20)
        ok("T05c-两次刷新后仍显示已否认", bool(d1) and bool(d2),
           "刷新 2 次 denied 卡片仍存在", "d1=%s d2=%s" % (d1, d2))

        a.ev("localStorage.clear()")
        a.reload(wait=4)
        nav(a, "profile")
        d3 = wait_js(a, "document.querySelectorAll('.siu-dim-group[data-pstate=\"denied\"] article[data-eid]').length", 20)
        ok("T05d-清localStorage后仍已否认", bool(d3), "denied 卡片存在", "count=%s" % d3)

        # 换浏览器（全新 profile / 无任何 localStorage）
        b2 = Browser()
        page_ready(b2, url)
        nav(b2, "profile")
        d4 = wait_js(b2, "document.querySelectorAll('.siu-dim-group[data-pstate=\"denied\"] article[data-eid]').length", 25)
        ok("T05e-换浏览器后仍已否认", bool(d4), "新浏览器 denied 卡片存在", "count=%s" % d4)
        b2.close()
        b2 = None

        # ================= T06 禁止某类推断 =================
        nav(a, "profile")
        wait_js(a, "!!document.querySelector('article[data-eid][data-pstate=\"inferred\"]')", 20)
        eid2 = a.ev("(function(){var e=document.querySelector('article[data-eid][data-pstate=\"inferred\"]'); return e?e.getAttribute('data-eid'):'';})()")
        dim2 = a.ev("window.__t.text('article[data-eid=\"%s\"] .siu-badge.type')" % eid2)
        before_n = a.ev("document.querySelectorAll('article[data-eid][data-pstate=\"inferred\"]').length")
        a.ev("window.__t.click('article[data-eid=\"%s\"] [data-pact=\"pf-block-dim\"]')" % eid2)
        sup = poll(lambda: [x for x in be.req("/profile/suppressed")[1]["items"] if x.get("enabled") in (1, True)] or None)
        a.reload(wait=4)
        nav(a, "profile")
        sec = wait_js(a, "window.__t.text('#profileSnapshotHost').indexOf('已禁止自动推断的维度') >= 0", 20)
        after_n = a.ev("document.querySelectorAll('article[data-eid][data-pstate=\"inferred\"]').length")
        ok("T06-禁止推断落库且界面生效", bool(sup) and bool(sec) and (after_n or 0) < (before_n or 0),
           "suppressed 后端非空；刷新后出现已禁止推断区块且 inferred 条目减少",
           json.dumps({"dim": dim2, "before": before_n, "after": after_n, "suppressed": sup}, ensure_ascii=False)[:400])

        # ================= T08 静音主题：queue 与 next 一致 =================
        be.req("/proactive/queue")
        nav(a, "proactive")
        got = wait_js(a, "!!document.querySelector('article[data-qid] [data-pact=\"pa-mute\"]')", 25)
        topic = a.ev("(function(){var b=document.querySelector('article[data-qid] [data-pact=\"pa-mute\"]'); return b?(b.getAttribute('data-topic')||''):'';})()")
        ok("T08a-队列有待回答候选", bool(got) and bool(topic), "存在可静音候选", "topic=" + str(topic))
        a.ev("window.__t.click('article[data-qid] [data-pact=\"pa-mute\"]')")
        q8 = poll(lambda: (lambda j: j if any((m.get("topic") == topic) for m in j.get("muted") or []) else None)(be.req("/proactive/queue")[1]))
        pend_topics = [p.get("topic") for p in (q8 or {}).get("pending") or []]
        nx = be.req("/proactive/next")[1]
        nx_topic = (nx.get("candidate") or {}).get("topic")
        dom8 = wait_js(a, "window.__t.text('#proactiveQueueHost').indexOf('已静音主题') >= 0", 20)
        ok("T08b-queue 排除静音主题且 next 不返回该主题", bool(q8) and topic not in pend_topics and nx_topic != topic and bool(dom8),
           "pending 不含该主题；next 候选也不属于该主题；DOM 有已静音区块",
           json.dumps({"pending_topics": pend_topics, "next_reason": nx.get("reason"), "next_topic": nx_topic,
                       "muted": q8 and q8.get("muted")}, ensure_ascii=False)[:400])

        # ================= T09 永久静音 + 解除 =================
        got2 = wait_js(a, "!!document.querySelector('article[data-qid] [data-pact=\"ps-perma-mute\"]')", 20)
        topic2 = a.ev("(function(){var b=document.querySelector('article[data-qid] [data-pact=\"ps-perma-mute\"]'); return b?(b.getAttribute('data-topic')||''):'';})()")
        a.ev("window.__t.click('article[data-qid] [data-pact=\"ps-perma-mute\"]')")
        q9 = poll(lambda: (lambda j: j if any((m.get("topic") == topic2 and m.get("until_at") is None) for m in j.get("muted") or []) else None)(be.req("/proactive/queue")[1]))
        dom9 = wait_js(a, "window.__t.text('#proactiveQueueHost').indexOf('永久静音') >= 0", 20)
        ok("T09a-永久静音 until_at=null", bool(got2) and bool(q9) and bool(dom9),
           "muted 条目 until_at=null / permanent=true；DOM 标注永久静音",
           json.dumps([m for m in (q9 or {}).get("muted") or [] if m.get("topic") == topic2], ensure_ascii=False)[:300])
        a.ev("window.__t.click('[data-pact=\"pa-unmute\"][data-topic=\"%s\"]')" % topic2)
        q9b = poll(lambda: True if not any((m.get("topic") == topic2) for m in be.req("/proactive/queue")[1].get("muted") or []) else None)
        ok("T09b-解除静音后从 muted 移除", bool(q9b), "该主题不再静音",
           json.dumps(be.req("/proactive/queue")[1].get("muted"), ensure_ascii=False)[:300])

        # ================= T10/T11 memory_types / use_memory 出站 =================
        a.ev("window.__siuHarness.setPrivacy({blockTypes: ['semantic','episodic','preference','task','reflection','interaction']})")
        ctx = json.loads(a.ev("JSON.stringify(window.__siuHarness.getChatContext())"))
        ok("T10a-类型开关只保留 goal", ctx.get("memory_types") == ["goal"] and ctx.get("use_memory") is True,
           "memory_types=['goal']", json.dumps(ctx, ensure_ascii=False))

        # 真实 UI 发送
        llm.reset()
        a.ev("(function(){var t=document.getElementById('messageInput'); t.value='E2E合成：花生和 CVPR 我该注意什么'; t.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendButton').click(); return true;})()")
        chip10 = wait_js(a, "!!document.querySelector('.siu-mem-chip')", 40)
        time.sleep(1.5)
        sent = llm.all_text()
        needle_goal = "我周末在准备 CVPR 2027 投稿"
        needle_sem = "我对花生过敏，点餐要避开"
        ok("T10b-类型过滤真实生效", (needle_goal in sent) and (needle_sem not in sent),
           "出站请求含 goal 记忆正文、不含 semantic 记忆正文",
           "contains_goal=%s contains_sem=%s reqs=%d" % (needle_goal in sent, needle_sem in sent, llm.count()))
        chip_attr = a.ev("(function(){var c=document.querySelector('.siu-mem-chip'); return c?c.getAttribute('data-ctx-source'):'';})()")
        chip_txt = a.ev("window.__t.text('.siu-mem-chip')")
        items_n = a.ev("document.querySelectorAll('.siu-mem-chip .siu-ctx-item').length")
        # 真正比较两个数量：DOM 条目数 == 后端 context_used.items 长度
        _, pv = be.req("/context/preview", "POST",
                       {"messages": [{"role": "user", "content": "E2E合成：花生和 CVPR 我该注意什么"}],
                        "use_memory": True, "memory_types": ["goal"]})
        expect_n = len(((pv or {}).get("context_used") or {}).get("items") or [])
        ok("T13-context chip 来自 items 且不重复计数",
           chip_attr == "context_used" and (items_n or 0) == expect_n and expect_n >= 1,
           "chip 标记 context_used；DOM 条目数 == context_used.items 长度",
           "attr=%s dom_items=%s api_items=%s text=%s" % (chip_attr, items_n, expect_n, (chip_txt or "")[:120]))
        # 派生路径也必须遵守类型限制：preference 画像不得借画像/时间线出站
        ok("T13b-类型限制覆盖画像派生块", "先讲底层原理" not in sent,
           "出站请求不含 preference 来源的画像/时间线正文", "sent_len=%d" % len(sent))
        # 记忆单一入口：请求体不再携带旧 memories 数组（重复注入路径已关闭）
        chat_reqs = [it for it in llm.requests
                     if any(m.get("role") == "user" and "花生和 CVPR" in str(m.get("content"))
                            for m in (it["body"].get("messages") or []))]
        last_body = (chat_reqs[-1]["body"] if chat_reqs else {}) or {}
        ok("T10c-旧memories字段不再发送", bool(last_body) and "memories" not in last_body,
           "出站 /chat 请求体没有 memories 字段", "keys=%s" % sorted(last_body.keys())[:12])

        # T11: 暂停 → use_memory=false，所有记忆注入关闭
        a.ev("window.__siuHarness.setPrivacy({paused: true})")
        ctx11 = json.loads(a.ev("JSON.stringify(window.__siuHarness.getChatContext())"))
        llm.reset()
        a.ev("(function(){var t=document.getElementById('messageInput'); t.value='E2E合成：再说一次 CVPR 和花生'; t.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendButton').click(); return true;})()")
        time.sleep(6)
        sent11 = llm.all_text()
        ok("T11-暂停后全部记忆不注入", ctx11.get("use_memory") is False and ctx11.get("memory_types") == []
           and (needle_goal not in sent11) and (needle_sem not in sent11),
           "请求 use_memory=false / memory_types=[]，出站不含任何记忆正文",
           json.dumps(ctx11, ensure_ascii=False) + " | reqs=%d" % llm.count())

        # ================= T07 暂停主动提问 =================
        a.ev("window.__siuHarness.setPrivacy({paused: false})")
        be.req("/proactive/settings", "POST", {"paused": False, "enabled": True})
        nav(a, "proactive")
        wait_js(a, "!!document.querySelector('[data-key=\"paused\"]')", 20)
        a.ev("window.__t.click('[data-key=\"paused\"]')")
        a.ev("window.__t.click('[data-pact=\"ps-save\"]')")
        p7 = poll(lambda: (be.req("/proactive/queue")[1].get("policy") or {}).get("status") == "paused" or None)
        dom7 = wait_js(a, "window.__t.text('#proactiveQueueHost').indexOf('已暂停提问') >= 0 && window.__t.count('article[data-qid]') === 0", 25)
        ok("T07-暂停后可见候选消失", bool(p7) and bool(dom7),
           "policy=paused；DOM 待回答为 0 且提示已暂停",
           json.dumps(be.req("/proactive/queue")[1].get("counts"), ensure_ascii=False))
        be.req("/proactive/settings", "POST", {"paused": False})

        # ================= T15 删除后恢复参与不复活 =================
        be.req("/memory/delete", "POST", {"memory_id": m_epi})
        r15 = be.req("/memory/usage", "POST", {"memory_id": m_epi, "enabled": True})[1]
        m15 = r15.get("memory") or {}
        ok("T15-已删除记忆不会因恢复参与复活", m15.get("status") == "deleted",
           "status 仍为 deleted", json.dumps({"status": m15.get("status"), "usage_enabled": m15.get("usage_enabled")}, ensure_ascii=False))

    finally:
        if b2:
            b2.close()
        if a:
            a.close()
        if be:
            be.stop()
            print("\n--- backend log tail ---\n" + be.log.read_text(encoding="utf-8", errors="replace")[-2000:], flush=True)
        if llm:
            llm.stop()

    summary = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "results": RESULTS,
               "pass": sum(1 for r in RESULTS if r["verdict"] == "PASS"),
               "fail": sum(1 for r in RESULTS if r["verdict"] != "PASS")}
    (OUT / "e2e_2_1_result.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n== SUMMARY == pass=%d fail=%d" % (summary["pass"], summary["fail"]), flush=True)
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
