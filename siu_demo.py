# -*- coding: utf-8 -*-
"""评委演示模式（``SIU_DEMO=1``）。

设计目标
========
评委现场没有 API Key，也不能让演示读写到本机真实个人数据。本模块在进程启动早期
完成三件事：

1. **数据隔离**：所有状态 / 凭据 / 设置 / 记忆 / Studio / Alpha 数据目录重定向到进程
   专属临时目录（``%TEMP%/siu_demo_<随机>``），仓库目录里的真实文件零读写。
2. **假模型顶替**：进程内起一个 OpenAI 兼容的本地服务（仅监听 127.0.0.1、随机端口），
   ``/chat``、Studio 生成、标题生成、离线简报全部打到它；不联网、不花钱。
3. **单用户旁路**：演示模式强制单用户，不走登录 / 注册 / 邀请码。

非演示模式（``SIU_DEMO`` 未设或为 0/false/off/no）下，:class:`DemoContext` 保持中性，
所有路径与模型行为与改造前完全一致。
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:  # 演示假口吻与 Alpha 线复用同一个本地替身
    from siu_agent.demo_llm import demo_llm
except Exception:  # noqa: BLE001 - 包缺失时降级为固定兜底文案
    def demo_llm(prompt: str, **kwargs) -> str:  # type: ignore[misc]
        return "演示模式：本地假模型回复。"


_DEMO_ENV = "SIU_DEMO"
BADGE = "演示模式 · 合成数据"


def is_demo_enabled() -> bool:
    """环境变量开关：1 / true / on / yes（不区分大小写）视为演示模式。"""
    return str(os.environ.get(_DEMO_ENV) or "").strip().lower() in ("1", "true", "on", "yes")


def _messages_to_prompt(body: dict) -> str:
    """把 OpenAI 请求体里的 messages 拼成一段文本，供假模型判定口吻。"""
    parts: list[str] = []
    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        content = m.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for piece in content:
                if isinstance(piece, dict) and isinstance(piece.get("text"), str):
                    parts.append(piece["text"])
    return "\n".join(parts)


def _split_chunks(text: str, size: int = 12) -> list[str]:
    return [text[i:i + size] for i in range(0, len(text), size)] or [""]


class _FakeHandler(BaseHTTPRequestHandler):
    """进程内 OpenAI 兼容假模型：支持流式 / 非流式两种 ``/chat/completions`` 形态。"""

    protocol_version = "HTTP/1.1"

    def log_message(self, *_args) -> None:  # 静默，不污染终端
        return

    def _send_json(self, status: int, obj: dict) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/").endswith("/models"):
            self._send_json(200, {"object": "list",
                                  "data": [{"id": "demo-model", "object": "model"}]})
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._send_json(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            body = {}
        reply = str(demo_llm(_messages_to_prompt(body)) or "").strip()
        if not reply:
            reply = "演示模式：本地假模型回复。"
        model = body.get("model") or "demo-model"

        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            for piece in _split_chunks(reply):
                frame = {
                    "id": "demo-1", "object": "chat.completion.chunk", "model": model,
                    "choices": [{"index": 0, "delta": {"content": piece},
                                 "finish_reason": None}],
                }
                self.wfile.write(
                    ("data: " + json.dumps(frame, ensure_ascii=False) + "\n\n").encode("utf-8"))
                self.wfile.flush()
            done = {
                "id": "demo-1", "object": "chat.completion.chunk", "model": model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            self.wfile.write(
                ("data: " + json.dumps(done, ensure_ascii=False) + "\n\n").encode("utf-8"))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            self.close_connection = True
            return

        self._send_json(200, {
            "id": "demo-1", "object": "chat.completion", "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": reply},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 8, "completion_tokens": 8, "total_tokens": 16},
        })


class DemoContext:
    """进程级演示上下文（单例）。

    属性：
        on: 是否演示模式。
        root: 演示临时目录（非演示模式为 ``None``）。
        fake_base_url: 进程内假模型的 OpenAI 兼容基址（非演示模式为空串）。
    """

    _instance: "DemoContext | None" = None

    def __init__(self) -> None:
        self.on = is_demo_enabled()
        self.root: Path | None = None
        self.fake_base_url = ""
        self._server: ThreadingHTTPServer | None = None
        if not self.on:
            return

        self.root = Path(tempfile.mkdtemp(prefix="siu_demo_"))
        # 下游包（Studio SQLite / Alpha 待办）数据目录重定向到临时根
        os.environ["SIU_STUDIO_DB"] = str(self.root / "studio_data" / "studio.db")
        os.environ["SIU_ALPHA_DIR"] = str(self.root / "alpha_demo")
        # Studio 生成线：允许走模型调用，但地址强制指向进程内假模型
        os.environ["SIU_STUDIO_LLM"] = "1"

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeHandler)
        port = self._server.server_address[1]
        self.fake_base_url = "http://127.0.0.1:%d/v1" % port
        os.environ["SIU_LLM_BASE_URL"] = self.fake_base_url
        os.environ["SIU_LLM_MODEL"] = "demo-model"
        os.environ["SIU_LLM_API_KEY"] = "demo-key"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    @classmethod
    def load(cls) -> "DemoContext":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def path(self, name: str) -> Path:
        if self.root is None:
            raise RuntimeError("非演示模式没有演示临时目录")
        return self.root / name

    def seeded_marker(self) -> Path:
        return self.path("demo_seeded.json")

    def is_seeded(self) -> bool:
        return self.on and self.seeded_marker().exists()

    def status_payload(self, seeded: bool) -> dict:
        return {
            "ok": True,
            "demo": self.on,
            "badge": BADGE if self.on else "",
            "data_root": str(self.root) if self.on else "",
            "seeded": bool(seeded),
        }
