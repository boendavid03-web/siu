# -*- coding: utf-8 -*-
"""演示模式（SIU_DEMO=1）后端契约与数据隔离验证。

覆盖：
- 开关解析；演示模式路径常量全部重定向到临时目录；
- /demo/status /seed /exit 契约形状；非演示模式 seed/exit 返回 400 not_in_demo；
- 种子计数（课 2 / 任务 3 / 模块 1 / 记忆 3 / 复盘 1）且幂等；
- 进程内假模型非流式/流式都能回话；
- 演示实例不会在复制出来的 appdir 里落真实状态文件。

全部使用临时目录与合成账号，不碰 8787 真实实例。
"""
from __future__ import annotations

import json
import os
import unittest
import urllib.request
from pathlib import Path

import tests.siu_test_support as support
import siu_demo


def _load(port: int, demo: bool, single_user: bool = True):
    d = support.make_appdir()
    if demo:
        os.environ["SIU_DEMO"] = "1"
    else:
        os.environ.pop("SIU_DEMO", None)
    siu_demo.DemoContext._instance = None
    mod = support.load_module(d, port, single_user=single_user)
    return d, mod


def _reset_env():
    os.environ.pop("SIU_DEMO", None)
    siu_demo.DemoContext._instance = None


class TestDemoFlag(unittest.TestCase):
    def test_truthy_values_enabled(self):
        for v in ("1", "true", "on", "yes", "TRUE", " Yes "):
            os.environ["SIU_DEMO"] = v
            self.assertTrue(siu_demo.is_demo_enabled(), v)

    def test_falsey_values_disabled(self):
        for v in ("0", "false", "off", "no", "", "x"):
            os.environ["SIU_DEMO"] = v
            self.assertFalse(siu_demo.is_demo_enabled(), v)

    def tearDown(self):
        os.environ.pop("SIU_DEMO", None)


class TestDemoHttpContract(unittest.TestCase):
    def setUp(self):
        self.port = support.free_port()
        self.appdir, self.mod = _load(self.port, demo=True)
        self.srv = support.LiveServer(self.mod, self.port)
        self.srv.__enter__()

    def tearDown(self):
        self.srv.__exit__()
        _reset_env()

    def test_status_shape(self):
        code, j = self.srv.request("/demo/status")
        self.assertEqual(code, 200)
        self.assertTrue(j["ok"])
        self.assertTrue(j["demo"])
        self.assertEqual(j["badge"], "演示模式 · 合成数据")
        self.assertTrue(Path(j["data_root"]).exists())
        self.assertIn("seeded", j)

    def test_seed_counts_and_idempotent(self):
        code, j = self.srv.request("/demo/seed", method="POST")
        self.assertEqual(code, 200, j)
        self.assertTrue(j["ok"])
        self.assertEqual(j["counts"], {
            "courses": 2, "tasks": 3, "modules": 1, "memories": 3, "reviews": 1})
        # 第二次导入幂等：计数不变、不重复堆叠
        code, j2 = self.srv.request("/demo/seed", method="POST")
        self.assertEqual(code, 200)
        self.assertEqual(j2["counts"], j["counts"])

    def test_seeded_data_readable(self):
        self.srv.request("/demo/seed", method="POST")
        code, state = self.srv.request("/state")
        self.assertEqual(code, 200)
        self.assertEqual(len(state.get("tasks") or []), 3)
        self.assertEqual(len(state.get("schedule") or []), 2)
        self.assertEqual(len(state.get("reviews") or []), 1)
        _, mem = self.srv.request("/memory/list")
        self.assertEqual(len(mem.get("items") or []), 3)
        _, mods = self.srv.request("/studio/modules")
        self.assertEqual(len(mods.get("items") or []), 1)
        self.assertEqual(mods["items"][0]["name"], "科研论文管理")
        self.assertEqual(mods["items"][0]["record_count"], 2)

    def test_exit_contract(self):
        code, j = self.srv.request("/demo/exit", method="POST")
        self.assertEqual(code, 200)
        self.assertTrue(j["ok"])
        self.assertEqual(j["next"], "restart_normal")

    def test_save_key_writes_only_model_config(self):
        # 演示模式唯一例外：把模型配置写进真实 settings.json，不写任何业务数据。
        code, j = self.srv.request("/demo/save-key", method="POST", body={
            "provider": "deepseek", "base_url": "https://api.deepseek.com",
            "model": "deepseek-flash"})
        self.assertEqual(code, 200, j)
        self.assertTrue(j["ok"])
        self.assertEqual(j["next"], "restart_full")
        real = self.mod.REAL_SETTINGS_PATH
        self.assertTrue(real.exists())
        stored = json.loads(real.read_text(encoding="utf-8"))
        self.assertEqual(stored["llm_provider"], "deepseek")
        self.assertEqual(stored["llm_base_url"], "https://api.deepseek.com")
        self.assertEqual(stored["llm_model"], "deepseek-flash")
        # 不含密钥与任何聊天 / 记忆 / 任务 / 课表 / 复盘业务字段
        self.assertNotIn("llm_api_key", stored)
        self.assertNotIn("llm_api_key_enc", stored)
        for banned in ("tasks", "schedule", "reviews", "memories", "records"):
            self.assertNotIn(banned, stored)
        # 临时根目录里的演示 settings 不应被这次保存污染
        self.assertFalse(self.mod.SETTINGS_PATH.exists())

    def test_save_key_rejects_unknown_provider(self):
        code, j = self.srv.request("/demo/save-key", method="POST",
                                   body={"provider": "nope-xyz"})
        self.assertEqual(code, 400)
        self.assertFalse(j["ok"])

    def test_fake_llm_non_stream(self):
        base = self.mod.DEMO.fake_base_url
        body = json.dumps({"model": "demo-model", "stream": False,
                            "messages": [{"role": "user", "content": "你好"}]}).encode("utf-8")
        req = urllib.request.Request(base + "/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        reply = data["choices"][0]["message"]["content"]
        self.assertTrue(reply.strip())

    def test_fake_llm_stream(self):
        base = self.mod.DEMO.fake_base_url
        body = json.dumps({"model": "demo-model", "stream": True,
                            "messages": [{"role": "user", "content": "讲一下待办"}]}).encode("utf-8")
        req = urllib.request.Request(base + "/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
        self.assertIn("chat.completion.chunk", raw)
        self.assertIn("[DONE]", raw)


class TestDemoIsolation(unittest.TestCase):
    def setUp(self):
        self.port = support.free_port()
        self.appdir, self.mod = _load(self.port, demo=True)

    def tearDown(self):
        _reset_env()

    def test_state_constants_redirected_to_temp_root(self):
        root = self.mod.DEMO.root
        self.assertTrue(root.is_absolute())
        for const in ("STATE_PATH", "AUTH_PATH", "SETTINGS_PATH", "PUSH_QUEUE_PATH",
                      "RAIN_PATH", "ACCESS_PATH", "PERSONA_STATE_PATH", "USER_DATA_DIR",
                      "USER_STATE_DIR", "AVATAR_DIR"):
            value = getattr(self.mod, const)
            self.assertTrue(str(value).startswith(str(root)),
                            "%s=%s 未落在临时目录 %s" % (const, value, root))

    def test_appdir_has_no_real_state_files_after_load(self):
        # 加载阶段不应在复制出来的 appdir 里写出任何真实状态文件
        for name in ("siu_state.json", "siu_auth.json", "settings.json",
                     "pushes_queue.json", "siu_persona.json", "siu_rain.json"):
            self.assertFalse((self.appdir / name).exists(), name)

    def test_config_points_to_local_fake(self):
        cfg = self.mod.CONFIG
        self.assertTrue(cfg["key_configured"])
        self.assertTrue(cfg["base_url"].startswith("http://127.0.0.1:"))
        self.assertEqual(cfg["model"], "demo-model")
        self.assertTrue(self.mod._single_user_mode())


class TestNormalModeRejectsDemo(unittest.TestCase):
    def setUp(self):
        self.port = support.free_port()
        self.appdir, self.mod = _load(self.port, demo=False, single_user=True)
        self.srv = support.LiveServer(self.mod, self.port)
        self.srv.__enter__()

    def tearDown(self):
        self.srv.__exit__()
        _reset_env()

    def test_status_reports_not_demo(self):
        code, j = self.srv.request("/demo/status")
        self.assertEqual(code, 200)
        self.assertFalse(j["demo"])

    def test_seed_rejected_outside_demo(self):
        code, j = self.srv.request("/demo/seed", method="POST")
        self.assertEqual(code, 400)
        self.assertFalse(j["ok"])
        self.assertEqual(j["code"], "not_in_demo")

    def test_exit_rejected_outside_demo(self):
        code, j = self.srv.request("/demo/exit", method="POST")
        self.assertEqual(code, 400)
        self.assertFalse(j["ok"])
        self.assertEqual(j["code"], "not_in_demo")

    def test_save_key_rejected_outside_demo(self):
        code, j = self.srv.request("/demo/save-key", method="POST",
                                   body={"provider": "deepseek", "api_key": "x"})
        self.assertEqual(code, 400)
        self.assertFalse(j["ok"])
        self.assertEqual(j["code"], "not_in_demo")


if __name__ == "__main__":
    unittest.main()
