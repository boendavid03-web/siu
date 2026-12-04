# -*- coding: utf-8 -*-
"""SIU 2.2 HTTP 闭环与出站隐私：真实 POST → 真代理 → 假模型捕获。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import siu_test_support as S  # noqa: E402
from mock_llm_server import MockLLM  # noqa: E402


def question(ids, q="最近你连续记录世界模型，这是阶段性探索还是长期方向？",
             topic="世界模型"):
    return json.dumps({"questions": [{
        "question": q, "topic": topic, "gap_type": "changing",
        "why": "近期多条记录集中在世界模型，此前较少",
        "expected_update": {"dimension": "interest_long", "key": "research_direction"},
        "evidence_ids": ids, "sensitivity": "normal", "follow_up_allowed": False,
    }]}, ensure_ascii=False)


EXTRACTION = json.dumps({
    "memory_candidates": [{
        "type": "semantic", "content": "近期在探索世界模型与社会导航结合",
        "explicit": True, "confidence": 0.7, "sensitivity": "normal",
    }],
    "profile_candidates": [{
        "dimension": "interest_long", "key": "research_direction",
        "value": "探索世界模型与社会导航结合", "explicit": True,
        "confidence": 0.7, "confirmed": False,
    }],
    "resolved_gaps": [], "remaining_gaps": [], "conflicts": [],
    "follow_up_candidate": None,
}, ensure_ascii=False)


class UnderstandingHttpTest(unittest.TestCase):
    def setUp(self):
        self.llm = MockLLM(reply="{}", host="127.0.0.1").start()
        self._env = {}
        for k, v in (("SIU_LLM_BASE_URL", self.llm.base_url + "/v1"),
                     ("SIU_LLM_API_KEY", "sk-test-fake"),
                     ("SIU_LLM_MODEL", "fake-model")):
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        self.appdir = S.make_appdir()
        self.port = S.free_port()
        self.mod = S.load_module(self.appdir, self.port)
        self.mod.notify_windows = lambda *a, **k: None
        self.server = S.LiveServer(self.mod, self.port).__enter__()
        self.user, self.token = self.server.register("主动理解甲", "T-1")
        self._req("POST", "/proactive/settings", {
            "enabled": True, "paused": False, "quiet_start": "00:00",
            "quiet_end": "00:00", "max_per_day": 10,
            "allow_topics": [], "block_topics": []})
        self._req("POST", "/understanding/settings", {
            "mode": "llm", "daily_llm_calls": 20, "max_questions_per_run": 2,
            "cooldown_minutes": 60, "auto_save": True, "require_confirm": False,
            "auto_analyze": True,
            "allow_followup": False, "feedback_learning": True})

    def tearDown(self):
        self.server.__exit__(None, None, None)
        self.llm.stop()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _req(self, method, path, body=None, token=None):
        code, j = self.server.request(path, method=method, body=body,
                                      token=token or self.token)
        self.assertEqual(code, 200, (path, code, j))
        return j

    def _add(self, content, mtype="semantic", entities=None, sensitivity="normal"):
        return self._req("POST", "/memory/add", {
            "content": content, "memory_type": mtype, "importance": 0.7,
            "sensitivity": sensitivity, "source": "manual",
            "structured": {"entities": entities or ["世界模型"]}})["memory"]["memory_id"]

    def _three_world_model(self):
        return [self._add("世界模型论文一：视频预测与规划"),
                self._add("世界模型论文二：机器人导航评测"),
                self._add("世界模型综述整理：训练目标对比")]

    def test_closed_loop_and_outbound_capture(self):
        ids = self._three_world_model()
        secret = self._add("合成敏感：我的病历与用药记录", "semantic",
                           ["病历"], sensitivity="sensitive")
        self._req("POST", "/memory/usage", {"memory_id": secret, "enabled": False})
        self.llm.capture.reply = question(ids)
        st = self._req("POST", "/understanding/analyze", {"force": True})
        self.assertEqual(st["persisted"], 1, st)
        qs = [r for r in self.mod._understanding_service(self.user["id"]).engine.recent_questions()
              if r.get("generated_by") == "llm"]
        self.assertEqual(len(qs), 1)
        qid = qs[0]["qid"]
        self.assertTrue(set(json.loads(qs[0]["evidence_ids"])).issubset(set(ids)))
        # 出站捕获：敏感且被禁用参与的原文不能出现在任何模型请求中
        sent = self.llm.all_text()
        self.assertNotIn("病历与用药", sent)
        self.assertNotIn("合成敏感", sent)
        self.assertIn("世界模型论文一", sent)

        queue = self._req("GET", "/proactive/queue")
        self.assertTrue(any(p["id"] == qid for p in queue["pending"]), queue)

        self.llm.capture.reply = EXTRACTION
        ans = self._req("POST", "/proactive/answer", {
            "qid": qid, "answer": "还没有完全确定，最近主要是想看看能不能和社会导航结合"})
        self.assertTrue(ans["ok"], ans)
        self.assertTrue(ans["uncertain"])
        self.assertTrue(ans["saved_memory_ids"])
        state = self._req("GET", "/understanding/state")
        self.assertTrue(any("社会导航" in (x.get("value") or "")
                            for x in state["understanding"]["uncertain"]))

        fb = self._req("POST", "/proactive/feedback",
                       {"qid": qid, "verdict": "helpful"})
        self.assertTrue(fb["ok"])
        stats = self._req("GET", "/understanding/state")["feedback"]["stats"]
        self.assertEqual(stats["世界模型"]["helpful"], 1)

    def test_auto_save_off_writes_nothing(self):
        ids = self._three_world_model()
        self.llm.capture.reply = question(ids)
        st = self._req("POST", "/understanding/analyze", {"force": True})
        self.assertEqual(st["persisted"], 1)
        qid = next(r["qid"] for r in
                   self.mod._understanding_service(self.user["id"]).engine.recent_questions()
                   if r.get("generated_by") == "llm")
        before = self._req("GET", "/memory/list?limit=200")["total"]
        self.llm.capture.reply = EXTRACTION
        ans = self._req("POST", "/proactive/answer",
                        {"qid": qid, "answer": "我是做世界模型的", "auto_save": False})
        self.assertFalse(ans.get("saved"))
        after = self._req("GET", "/memory/list?limit=200")["total"]
        self.assertEqual(before, after)

    def test_panel_load_does_not_call_model_without_consent(self):
        ids = self._three_world_model()
        self.llm.capture.reply = question(ids)
        self._req("POST", "/understanding/settings", {"auto_analyze": False})
        before = self.llm.count()
        self._req("GET", "/proactive/queue")
        self._req("GET", "/proactive/next")
        self.assertEqual(self.llm.count(), before)
        # Explicit button/API is an intentional request and still works.
        st = self._req("POST", "/understanding/analyze", {"force": True})
        self.assertEqual(st["persisted"], 1)
        self.assertGreater(self.llm.count(), before)

    def test_repeat_refresh_one_llm_call(self):
        ids = self._three_world_model()
        self.llm.capture.reply = question(ids)
        self._req("GET", "/proactive/queue")
        n1 = self.llm.count()
        self._req("GET", "/proactive/queue")
        self._req("GET", "/proactive/queue")
        self.assertEqual(self.llm.count(), n1)
        # 显式 analyze（非 force）也应命中冷却缓存
        self._req("POST", "/understanding/analyze", {})
        self.assertEqual(self.llm.count(), n1)

    def test_model_failure_degrades_without_breaking_chat(self):
        self._three_world_model()
        self.llm.capture.fail_status = 500
        st = self._req("POST", "/understanding/analyze", {"force": True})
        self.assertEqual(st["mode"], "rules")
        self.assertTrue(st["llm_called"])
        # 普通聊天仍可用（假模型 500 时 /chat 会返回错误事件，但连接不崩）
        code, payload = self.server.request("/chat", method="POST", token=self.token,
                                            body={"messages": [{"role": "user",
                                                                "content": "你好"}],
                                                  "stream": False},
                                            raw=True)
        self.assertIn(code, (200, 502))

    def test_disabled_source_blocks_delivery(self):
        ids = self._three_world_model()
        self.llm.capture.reply = question(ids)
        st = self._req("POST", "/understanding/analyze", {"force": True})
        self.assertEqual(st["persisted"], 1)
        qid = next(r["qid"] for r in
                   self.mod._understanding_service(self.user["id"]).engine.recent_questions()
                   if r.get("generated_by") == "llm")
        for mid in ids:
            self._req("POST", "/memory/usage", {"memory_id": mid, "enabled": False})
        queue = self._req("GET", "/proactive/queue")
        self.assertFalse(any(p["id"] == qid for p in queue["pending"]))
        self.assertTrue(any(b["id"] == qid for b in queue["blocked_pending"]), queue)


if __name__ == "__main__":
    unittest.main(verbosity=2)
