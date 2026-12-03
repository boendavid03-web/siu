# -*- coding: utf-8 -*-
"""P02/P03/P04/P12/P15 的 HTTP 出站验证：直接检查假模型收到的请求正文。

不是 /context/preview，而是真实 POST /chat → 真实代理 → 假模型，
断言 system 里到底有没有派生信息。
"""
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


class ProvenanceOutboundTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.llm = MockLLM(reply="收到", host="0.0.0.0").start()
        cls._env = {}
        for k, v in (("SIU_LLM_BASE_URL", "http://127.0.0.2:%d/v1" % cls.llm.port),
                     ("SIU_LLM_API_KEY", "sk-test-fake"),
                     ("SIU_LLM_MODEL", "fake-model")):
            cls._env[k] = os.environ.get(k)
            os.environ[k] = v
        cls.appdir = S.make_appdir()
        cls.port = S.free_port()
        cls.mod = S.load_module(cls.appdir, cls.port)
        cls.mod.notify_windows = lambda *a, **k: None
        cls.server = S.LiveServer(cls.mod, cls.port).__enter__()
        cls.user, cls.token = cls.server.register("来源甲", "T-1")

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)
        cls.llm.stop()
        for k, v in cls._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    # ------------------------------------------------------------------
    def _add(self, mtype, text, sensitivity="normal"):
        code, j = self.server.request("/memory/add", method="POST", token=self.token,
                                      body={"memory_type": mtype, "content": text,
                                            "sensitivity": sensitivity})
        self.assertEqual(code, 200, j)
        return j["memory"]["memory_id"]

    def _chat(self, text, memory_types=None, use_memory=True):
        self.llm.reset()
        body = {"messages": [{"role": "user", "content": text}],
                "use_memory": use_memory}
        if memory_types is not None:
            body["memory_types"] = memory_types
        code, raw = self.server.request("/chat", method="POST", token=self.token,
                                        body=body, raw=True)
        self.assertEqual(code, 200)
        return self.llm.all_text(), raw.decode("utf-8", "replace")

    def test_multi_source_derived_blocked_in_real_request(self):
        goal = self._add("goal", "目标：申请 28Fall 具身智能 PhD")
        pref = self._add("preference", "合成偏好：先讲底层原理再给结论")
        # 触发投影：一条画像同时来自 goal + preference
        self.server.request("/profile/snapshot", token=self.token)
        # 直接把混合来源写入画像库（模拟融合条目）
        um = self.mod._user_model_store(self.user["id"])
        um.upsert("goal_long", "28Fall融合", "融合条目：申请 28Fall，且先讲底层原理",
                  source="memory", memory_ids=[goal, pref])
        _, snap = self.server.request("/profile/snapshot", token=self.token)
        vals = [e.get("value") for arr in (snap.get("dimensions") or {}).values()
                for e in arr]
        self.assertIn("融合条目：申请 28Fall，且先讲底层原理", vals)  # 确认条目真实存在
        _, pv = self.server.request("/context/preview", method="POST", token=self.token,
                                    body={"messages": [{"role": "user",
                                                        "content": "申请季 底层原理 怎么安排"}],
                                          "use_memory": True, "memory_types": ["goal"]})
        self.assertNotIn("融合条目", pv.get("system_extra") or "")
        self.assertTrue(any(d.get("reason") == "memory_type"
                            for d in pv["context_used"]["dropped_items"]))
        sent, _ = self._chat("申请季 底层原理 怎么安排", memory_types=["goal"])
        self.assertIn("28Fall", sent)
        self.assertNotIn("先讲底层原理", sent)
        self.assertNotIn("融合条目", sent)

    def test_sensitive_source_summary_not_sent_remote(self):
        # 默认远程策略只允许 normal
        self._add("semantic", "合成敏感：某医院的就诊记录编号 H-7788",
                  sensitivity="sensitive")
        self.server.request("/profile/snapshot", token=self.token)
        _, pv = self.server.request("/context/preview", method="POST", token=self.token,
                                    body={"messages": [{"role": "user",
                                                        "content": "就诊记录怎么整理"}],
                                          "use_memory": True,
                                          "memory_types": ["semantic"]})
        self.assertGreaterEqual(pv["context_used"]["dropped"]["privacy"], 1)
        sent, _ = self._chat("就诊记录怎么整理", memory_types=["semantic"])
        self.assertNotIn("H-7788", sent)
        self.assertNotIn("就诊记录编号", sent)


if __name__ == "__main__":
    unittest.main()
