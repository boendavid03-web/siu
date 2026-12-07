# -*- coding: utf-8 -*-
"""SIU 2.3 Studio · 路由层 LLM 接线（P1 最小可用版）验证。

证据必须来自**真实 HTTP 路由**（``POST /studio/preview`` / ``/revise``），
不在单测里直接调 generator/editor；模型是本地 mock HTTP server，绝不打付费接口。

覆盖：
- 已授权且配置了模型 → 注入真实 callable，mock 被调用 1 次，manifest 来自模型内容，
  响应与日志带 ``manifest_by=llm``；出站 body 不含记忆 / 画像字段与私人记忆正文。
- 授权开关关闭 → mock **零调用**，仍返回模板降级结果。
- 开关打开但模型未配置 → mock 零调用，模板降级。
- ``/revise`` 同样在授权后走模型，未授权走本地规则。
"""
from __future__ import annotations

import copy
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import siu_test_support as support  # noqa: E402
from mock_llm_server import MockLLM  # noqa: E402

from siu_studio import templates  # noqa: E402

# 授权开关名（与 routes.py 保持一致）：SIU_STUDIO_LLM=1 才允许出站。
SWITCH_ENV = "SIU_STUDIO_LLM"
PRIVATE_KEYS = {"memory", "memories", "profile", "user_model",
                "preferences", "histories", "history"}


def _wired_reply() -> str:
    """模型产出的合法 manifest：唯一 id，便于和模板 / 通用兜底区分。"""
    raw = copy.deepcopy(templates.TEMPLATES[0])
    raw["id"] = "wired-demo"
    raw["name"] = "路由注入验证"
    raw["description"] = "证明 manifest 来自模型而不是模板"
    return json.dumps(raw, ensure_ascii=False)


class StudioLlmWiringTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.appdir = support.make_appdir()
        cls.store_dir = Path(tempfile.mkdtemp(prefix="siu_studio_llm_db_"))
        os.environ["SIU_STUDIO_DB"] = str(cls.store_dir / "studio.db")
        cls.port = support.free_port()
        cls.mod = support.load_module(cls.appdir, cls.port, single_user=False)
        cls.live = support.LiveServer(cls.mod, cls.port)
        cls.live.__enter__()
        cls.user, cls.token = cls.live.register("路由验证员", "T-1")
        cls.mock = MockLLM(reply="").start()

    @classmethod
    def tearDownClass(cls):
        cls.mock.stop()
        cls.live.__exit__(None, None, None)
        shutil.rmtree(cls.appdir, ignore_errors=True)
        shutil.rmtree(cls.store_dir, ignore_errors=True)
        os.environ.pop("SIU_STUDIO_DB", None)
        for k in (SWITCH_ENV, "SIU_LLM_BASE_URL", "SIU_LLM_MODEL",
                  "SIU_LLM_API_KEY", "SIU_LLM_PROVIDER"):
            os.environ.pop(k, None)

    # ---------- 小工具 ----------

    def _set_llm_env(self, enabled: bool, *, configured: bool = True) -> None:
        os.environ[SWITCH_ENV] = "1" if enabled else "0"
        if configured:
            os.environ["SIU_LLM_BASE_URL"] = self.mock.base_url
            os.environ["SIU_LLM_MODEL"] = "mock-model"
            os.environ["SIU_LLM_API_KEY"] = "mock-key"
            os.environ.pop("SIU_LLM_PROVIDER", None)
        else:
            for k in ("SIU_LLM_BASE_URL", "SIU_LLM_MODEL", "SIU_LLM_API_KEY"):
                os.environ.pop(k, None)

    def _preview(self, description: str):
        return self.live.request("/studio/preview", method="POST", token=self.token,
                                 body={"description": description})

    # ---------- 用例 ----------

    def test_01_preview_uses_llm_when_authorized(self):
        self.mock.capture.reply = _wired_reply()
        self.mock.reset()
        self._set_llm_env(True)

        # 先种一条私人记忆，证明默认不带私人上下文（它不会出现在出站 body 里）。
        marker = "秘密标记-路由注入-20261207"
        code, _ = self.live.request("/memory/add", method="POST", token=self.token,
                                    body={"content": marker, "memory_type": "semantic"})
        self.assertEqual(code, 200)

        buf = io.StringIO()
        old_stderr = sys.stderr
        sys.stderr = buf
        try:
            code, j = self._preview("做一个用来验证路由接线的功能模块")
        finally:
            sys.stderr = old_stderr

        self.assertEqual(code, 200, j)
        # manifest 确实来自模型内容，而不是模板 / 兜底
        self.assertEqual(j["manifest"]["id"], "wired-demo")
        self.assertEqual(j["manifest"]["name"], "路由注入验证")
        # 路由响应带归因
        self.assertEqual(j["manifest_by"], "llm")
        self.assertEqual(j["llm_attempts"], 1)
        # 假模型确实被调用过一次
        self.assertEqual(self.mock.count(), 1)

        # 日志同样能看出来源与尝试次数
        log = buf.getvalue()
        self.assertIn("manifest_by=llm", log)
        self.assertIn("attempts=1", log)

        # 出站请求体：不含记忆 / 画像字段，也不含私人记忆正文
        body = self.mock.requests[0]["body"]
        self.assertTrue(PRIVATE_KEYS.isdisjoint(body.keys()), body.keys())
        self.assertEqual(body["messages"][0]["role"], "user")
        self.assertNotIn(marker, body["messages"][0]["content"])
        # 预算上限确实下发到请求体
        self.assertIn("max_tokens", body)

    def test_02_preview_zero_call_when_switch_off(self):
        self.mock.capture.reply = _wired_reply()
        self.mock.reset()
        self._set_llm_env(False)

        code, j = self._preview("我要管理科研论文：标题、期刊、状态、投稿日期")
        self.assertEqual(code, 200, j)
        # 授权关闭：假模型零调用
        self.assertEqual(self.mock.count(), 0)
        # 仍走模板降级，行为不变
        self.assertEqual(j["manifest_by"], "template")
        self.assertEqual(j["llm_attempts"], 0)
        self.assertEqual(j["manifest"]["id"], "paper-manager")

    def test_03_preview_zero_call_when_model_unconfigured(self):
        self.mock.capture.reply = _wired_reply()
        self.mock.reset()
        self._set_llm_env(True, configured=False)

        code, j = self._preview("我要管理科研论文：标题、期刊、状态")
        self.assertEqual(code, 200, j)
        self.assertEqual(self.mock.count(), 0)
        self.assertEqual(j["manifest_by"], "template")
        self.assertEqual(j["llm_attempts"], 0)

    def test_04_revise_uses_llm_when_authorized(self):
        # 先装一个本地模板模块，供 revise 修改。
        code, j = self.live.request(
            "/studio/preview", method="POST", token=self.token,
            body={"manifest": copy.deepcopy(templates.TEMPLATES[0])})
        self.assertEqual(code, 200, j)
        code, j2 = self.live.request(
            "/studio/install", method="POST", token=self.token,
            body={"plan_token": j["plan_token"], "manifest": j["manifest"]})
        self.assertEqual(code, 200, j2)

        self.mock.capture.reply = _wired_reply()
        self.mock.reset()
        self._set_llm_env(True)

        code, j3 = self.live.request(
            "/studio/modules/paper-manager/revise", method="POST", token=self.token,
            body={"instruction": "按模型给出的定义整体替换这个模块"})
        self.assertEqual(code, 200, j3)
        self.assertEqual(self.mock.count(), 1)
        self.assertEqual(j3["manifest_by"], "llm")
        self.assertEqual(j3["llm_attempts"], 1)
        self.assertEqual(j3["manifest"]["id"], "wired-demo")

    def test_05_revise_zero_call_when_switch_off(self):
        self.mock.capture.reply = _wired_reply()
        self.mock.reset()
        self._set_llm_env(False)

        code, j = self.live.request(
            "/studio/modules/paper-manager/revise", method="POST", token=self.token,
            body={"instruction": "加一个字段：备注，长文本"})
        self.assertEqual(code, 200, j)
        self.assertEqual(self.mock.count(), 0)
        self.assertEqual(j["manifest_by"], "rule")
        self.assertEqual(j["llm_attempts"], 0)

    def test_06_default_on_when_switch_absent(self):
        """不设 SIU_STUDIO_LLM 也要走模型（普通用户不会配环境变量）。"""
        self.mock.capture.reply = _wired_reply()
        self.mock.reset()
        os.environ.pop(SWITCH_ENV, None)
        os.environ["SIU_LLM_BASE_URL"] = self.mock.base_url
        os.environ["SIU_LLM_MODEL"] = "mock-model"
        os.environ["SIU_LLM_API_KEY"] = "mock-key"
        os.environ.pop("SIU_LLM_PROVIDER", None)
        try:
            code, j = self._preview("做一个用来验证默认开启的功能模块")
            self.assertEqual(code, 200, j)
            self.assertEqual(self.mock.count(), 1)
            self.assertEqual(j["manifest_by"], "llm")
            self.assertEqual(j["manifest_source"], "model")
            self.assertEqual(j["fallback_reason"], "")
        finally:
            for k in ("SIU_LLM_BASE_URL", "SIU_LLM_MODEL", "SIU_LLM_API_KEY"):
                os.environ.pop(k, None)

    def test_07_falls_back_to_settings_json_config(self):
        """环境变量全空时，从 settings.json（proxy CONFIG）接线，而不是永远模板。"""
        import types

        fake = types.ModuleType("siu_deepseek_proxy")
        fake.CONFIG = {"base_url": self.mock.base_url, "model": "mock-model",
                       "provider": "deepseek", "api_key": "mock-key"}
        old = sys.modules.get("siu_deepseek_proxy")
        sys.modules["siu_deepseek_proxy"] = fake
        for k in (SWITCH_ENV, "SIU_LLM_BASE_URL", "SIU_LLM_MODEL",
                  "SIU_LLM_API_KEY", "SIU_LLM_PROVIDER"):
            os.environ.pop(k, None)
        self.mock.capture.reply = _wired_reply()
        self.mock.reset()
        try:
            code, j = self._preview("做一个验证设置文件接线的功能模块")
            self.assertEqual(code, 200, j)
            self.assertEqual(self.mock.count(), 1)
            self.assertEqual(j["manifest_by"], "llm")
            self.assertEqual(j["manifest_source"], "model")
        finally:
            if old is not None:
                sys.modules["siu_deepseek_proxy"] = old
            else:
                sys.modules.pop("siu_deepseek_proxy", None)

    def test_08_fallback_reason_surfaces_when_model_output_invalid(self):
        """模型输出非法 JSON：重试 1 次后降级模板，必须带原因而非静默成功。"""
        os.environ[SWITCH_ENV] = "1"
        os.environ["SIU_LLM_BASE_URL"] = self.mock.base_url
        os.environ["SIU_LLM_MODEL"] = "mock-model"
        os.environ["SIU_LLM_API_KEY"] = "mock-key"
        os.environ.pop("SIU_LLM_PROVIDER", None)
        self.mock.capture.reply = "好的，我来帮你做一个模块（这里故意不是 JSON）"
        self.mock.reset()
        try:
            code, j = self._preview("我要管理科研论文：标题、期刊、状态")
            self.assertEqual(code, 200, j)
            self.assertEqual(j["manifest_by"], "template")
            self.assertEqual(j["manifest_source"], "template")
            self.assertEqual(j["llm_attempts"], 2)  # 首轮 + 恰好一次重试
            self.assertTrue(j["fallback_reason"])
            self.assertIn("模型", j["fallback_reason"])
        finally:
            for k in (SWITCH_ENV, "SIU_LLM_BASE_URL", "SIU_LLM_MODEL", "SIU_LLM_API_KEY"):
                os.environ.pop(k, None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
