# -*- coding: utf-8 -*-
"""Alpha 面板的人格回答模型注入。

优先用设置里的真实模型（settings.json → proxy CONFIG），拿不到就退回本地
规则假模型，并把用哪一路如实告诉前端（``engine`` = ``model`` / ``rule``），
避免评委把规则句误当成模型输出。

出站只带人格 prompt 本身，不附记忆 / 画像 / 历史。
"""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Callable, Optional, Tuple

from .demo_llm import make_demo_llm

_TIMEOUT = 45.0


def _demo_mode() -> bool:
    return str(os.environ.get("SIU_DEMO") or "").strip().lower() in ("1", "true", "on", "yes")


def _model_config() -> Optional[dict]:
    """取真实模型配置；演示模式 / 未配 Key / 显式关闭时返回 None。"""
    if _demo_mode():
        return None
    if str(os.environ.get("SIU_PERSONA_LLM") or "").strip().lower() in ("0", "false", "off"):
        return None
    try:
        import siu_deepseek_proxy as proxy  # noqa: PLC0415 延迟导入，避免循环依赖
        cfg = getattr(proxy, "CONFIG", None)
    except Exception:  # noqa: BLE001 独立运行（测试）时没有 proxy
        cfg = None
    if not isinstance(cfg, dict):
        return None
    base_url = str(cfg.get("base_url") or "").strip().rstrip("/")
    model = str(cfg.get("model") or "").strip()
    api_key = str(cfg.get("api_key") or "").strip()
    if not base_url or not model or not api_key:
        return None
    return {"base_url": base_url, "model": model, "api_key": api_key}


def make_persona_llm() -> Tuple[Callable[..., str], str]:
    """返回 ``(llm, engine)``；engine 为 ``model`` 或 ``rule``。"""
    cfg = _model_config()
    if cfg is None:
        return make_demo_llm(), "rule"

    def call(prompt: str, *, persona_id: str = "", budget=None, role: str = "persona",
             **_kwargs) -> str:
        max_tokens = int(getattr(budget, "max_output_tokens", 0) or 480)
        body = {
            "model": cfg["model"],
            "stream": False,
            "temperature": 0.8 if role == "persona" else 0.4,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": str(prompt or "")}],
        }
        req = urllib.request.Request(
            cfg["base_url"] + "/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + cfg["api_key"]},
            method="POST")
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8") or "{}")
        text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        if not str(text).strip():
            raise RuntimeError("model_empty")
        return str(text)

    return call, "model"
