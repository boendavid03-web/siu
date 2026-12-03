# -*- coding: utf-8 -*-
"""T12：远程模型前的隐私闸门（用 /context/preview 断言实际要发送的 system）。

不发真实模型请求：/context/preview 返回的 system_extra 就是 /chat 会拼进
system 的那一段，因此可以零额度验证"敏感内容到底会不会出站"。
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import siu_test_support as S  # noqa: E402


class RemotePrivacyGatewayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._old_base = os.environ.get("SIU_LLM_BASE_URL")
        cls._old_key = os.environ.get("SIU_LLM_API_KEY")
        cls._old_model = os.environ.get("SIU_LLM_MODEL")
        # 非回环地址：endpoint_is_local=False → 按远程策略过滤
        os.environ["SIU_LLM_BASE_URL"] = "http://10.99.0.1:9/v1"
        os.environ["SIU_LLM_API_KEY"] = "sk-test-fake"
        os.environ["SIU_LLM_MODEL"] = "fake-model"
        cls.appdir = S.make_appdir()
        cls.port = S.free_port()
        cls.mod = S.load_module(cls.appdir, cls.port)
        cls.mod.notify_windows = lambda *a, **k: None
        cls.server = S.LiveServer(cls.mod, cls.port).__enter__()
        cls.user, cls.token = cls.server.register("远程隐私甲", "T-1")

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)
        for key, val in (("SIU_LLM_BASE_URL", cls._old_base),
                         ("SIU_LLM_API_KEY", cls._old_key),
                         ("SIU_LLM_MODEL", cls._old_model)):
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val

    def _add(self, text, sensitivity="normal", mtype="preference"):
        code, j = self.server.request("/memory/add", method="POST", token=self.token,
                                      body={"memory_type": mtype, "content": text,
                                            "sensitivity": sensitivity})
        self.assertEqual(code, 200, j)
        return j["memory"]["memory_id"]

    def test_normal_passes_remote_sensitive_blocked(self):
        self._add("普通记忆：周三下午要交通信原理实验报告")
        self._add("我的秘密代号是 ZQ7X9K", sensitivity="sensitive")
        code, j = self.server.request("/context/preview", method="POST", token=self.token,
                                      body={"messages": [{"role": "user",
                                                          "content": "通信原理实验报告和秘密代号"}],
                                            "use_memory": True})
        self.assertEqual(code, 200, j)
        self.assertFalse(j["local_model"])
        self.assertIn("通信原理实验报告", j["system_extra"])
        self.assertNotIn("ZQ7X9K", j["system_extra"])
        self.assertGreaterEqual(j["context_used"]["dropped"]["privacy"], 1)

    def test_private_blocked_until_granted(self):
        self._add("私事：周五晚上去看牙医", sensitivity="private")
        body = {"messages": [{"role": "user", "content": "周五晚上安排"}], "use_memory": True}
        _, j = self.server.request("/context/preview", method="POST", token=self.token, body=body)
        self.assertNotIn("看牙医", j["system_extra"])

        code, j = self.server.request("/privacy/settings", method="POST", token=self.token,
                                      body={"remote_sensitivity": ["normal", "private"]})
        self.assertEqual(code, 200, j)
        _, j = self.server.request("/context/preview", method="POST", token=self.token, body=body)
        self.assertIn("看牙医", j["system_extra"])

    def test_allow_memory_off_kills_all_memory_blocks(self):
        self._add("普通记忆：午饭吃的是番茄牛腩")
        code, j = self.server.request("/privacy/settings", method="POST", token=self.token,
                                      body={"allow_memory": False})
        self.assertEqual(code, 200, j)
        _, j = self.server.request("/context/preview", method="POST", token=self.token,
                                   body={"messages": [{"role": "user", "content": "午饭"}],
                                         "use_memory": True})
        self.assertNotIn("番茄牛腩", j["system_extra"])
        self.server.request("/privacy/settings", method="POST", token=self.token,
                            body={"allow_memory": True})


if __name__ == "__main__":
    unittest.main()
