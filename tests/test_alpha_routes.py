# -*- coding: utf-8 -*-
"""Alpha HTTP 入口（siu_agent.routes）联调 smoke：真的起后端、真的发 HTTP。

只测「接线是否通」这一层（路由、鉴权转交、返回结构、确认闸门），
引擎语义由 tests/test_persona_engine.py 与 tests/test_runtime_engine.py 负责。
数据一律写到临时 appdir 的 alpha_demo，不碰真实目录。
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

import siu_test_support as S


class AlphaRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.appdir = S.make_appdir()
        cls.alpha_dir = Path(tempfile.mkdtemp(prefix="siu_alpha_http_"))
        os.environ["SIU_ALPHA_DIR"] = str(cls.alpha_dir)
        cls.port = S.free_port()
        cls.mod = S.load_module(cls.appdir, cls.port, single_user=True)
        cls.server = S.LiveServer(cls.mod, cls.port).__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)

    def req(self, path, method="GET", body=None, raw=False):
        return self.server.request(path, method=method, body=body, raw=raw)

    # -- 人格 ---------------------------------------------------------------
    def test_persona_list_returns_16(self):
        code, data = self.req("/alpha/persona")
        self.assertEqual(code, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["items"]), 16)
        first = data["items"][0]
        for key in ("id", "name", "summary"):
            self.assertIn(key, first)

    def test_persona_respond_two_replies_plus_synthesis(self):
        _, listing = self.req("/alpha/persona")
        ids = [p["id"] for p in listing["items"][:2]]
        code, data = self.req("/alpha/persona/respond", method="POST",
                              body={"question": "这周该先做哪件事？", "persona_ids": ids})
        self.assertEqual(code, 200)
        self.assertEqual([r["persona_id"] for r in data["replies"]], ids)
        texts = [r["reply_text"] for r in data["replies"]]
        self.assertEqual(len(texts), 2)
        self.assertNotEqual(texts[0], texts[1], "不同人格应给出不同口吻")
        self.assertTrue(all(texts))
        self.assertIsNotNone(data["synthesis"])
        self.assertIn("综合", data["synthesis"]["reply_text"])

    def test_persona_respond_rejects_empty_ids(self):
        code, data = self.req("/alpha/persona/respond", method="POST",
                              body={"question": "随便问问", "persona_ids": []})
        self.assertEqual(code, 400)
        self.assertEqual(data["code"], "bad_request")

    def test_persona_respond_rejects_over_limit(self):
        _, listing = self.req("/alpha/persona")
        ids = [p["id"] for p in listing["items"][:5]]
        code, data = self.req("/alpha/persona/respond", method="POST",
                              body={"question": "问一句", "persona_ids": ids})
        self.assertEqual(code, 429)

    # -- 运行时 -------------------------------------------------------------
    def test_runtime_tools_listed(self):
        code, data = self.req("/alpha/runtime/tools")
        self.assertEqual(code, 200)
        names = [t["name"] for t in data["items"]]
        self.assertIn("read_todos", names)
        self.assertIn("write_todo", names)
        write = [t for t in data["items"] if t["name"] == "write_todo"][0]
        self.assertTrue(write["requires_confirmation"])

    def test_runtime_run_reads_todos_and_proposes(self):
        code, data = self.req("/alpha/runtime/run", method="POST",
                              body={"task": "看看我这周的待办"})
        self.assertEqual(code, 200)
        self.assertEqual([s["tool_name"] for s in data["steps"]], ["read_todos"])
        self.assertTrue(data["results"][0]["ok"])
        self.assertIn("交高频电路实验报告", data["proposal"])
        self.assertNotIn("{'title'", data["proposal"])
        self.assertTrue(data["confirmation_id"])

    def test_runtime_confirm_requires_token(self):
        code, data = self.req("/alpha/runtime/confirm", method="POST",
                              body={"title": "无凭证写入"})
        self.assertEqual(code, 400)
        self.assertEqual(data["code"], "confirmation_required")
        self.assertFalse((self.alpha_dir / "todos.json").exists()
                         and "无凭证写入" in (self.alpha_dir / "todos.json").read_text(encoding="utf-8"))

    def test_runtime_confirm_writes_real_file(self):
        todos = self.alpha_dir / "todos.json"
        _, run = self.req("/alpha/runtime/run", method="POST", body={"task": "安排一个跟进"})
        # run 已确保演示待办文件被种子化，这里再数一次基线
        before = len(json.loads(todos.read_text(encoding="utf-8")))
        code, data = self.req("/alpha/runtime/confirm", method="POST",
                              body={"title": "跟进：写实验报告", "confirmation_id": run["confirmation_id"]})
        self.assertEqual(code, 200, data)
        items = json.loads(todos.read_text(encoding="utf-8"))
        self.assertEqual(len(items), before + 1)
        self.assertEqual(items[-1]["title"], "跟进：写实验报告")
        self.assertEqual(items[-1]["status"], "pending")

    # -- 面板脚本 -----------------------------------------------------------
    def test_panel_js_served(self):
        code, raw = self.req("/alpha/panel.js", raw=True)
        self.assertEqual(code, 200)
        body = raw if isinstance(raw, str) else raw.decode("utf-8", "replace")
        self.assertIn("SIUAlpha", body)
        self.assertIn("data-alpha-panel", body)

    def test_unknown_alpha_route_404(self):
        code, data = self.req("/alpha/nope")
        self.assertEqual(code, 404)
        self.assertEqual(data["code"], "not_found")


if __name__ == "__main__":
    unittest.main()
