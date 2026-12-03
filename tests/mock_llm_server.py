"""Mock OpenAI-compatible LLM server.

用途：捕获 SIU 每一次真实的模型出站请求，用来证明「哪些数据被发出去了」。
这是隐私过滤（Phase A2）与记忆唯一来源（Phase A1）唯一可信的证据来源：
只看 Memory API 或 DB 不算验证，必须断言请求体里到底有没有那条内容。

用法（测试里）：
    from tests.mock_llm_server import MockLLM
    with MockLLM(reply="好的") as llm:
        CONFIG["base_url"] = llm.base_url   # 或环境变量 SIU_LLM_BASE_URL
        ...
        assert llm.count() == 1
        assert "不该出现的记忆" not in llm.all_text()

命令行单独跑：
    python tests/mock_llm_server.py --port 9100
    然后 GET http://127.0.0.1:9100/__requests 查看抓到的请求
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _Capture:
    def __init__(self) -> None:
        self.items = []
        self.lock = threading.Lock()
        self.reply = "（mock 回复）"
        self.fail_status = 0

    def add(self, path: str, headers: dict, raw: bytes, payload: dict) -> None:
        text = raw.decode("utf-8", "replace")
        # 归一化文本：json.dumps 默认会把中文转成 \uXXXX，
        # 断言中文时不能只比 raw，否则会漏判。
        try:
            normalized = json.dumps(payload, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            normalized = text
        with self.lock:
            self.items.append(
                {
                    "ts": time.time(),
                    "path": path,
                    "headers": dict(headers),
                    "body": payload,
                    "raw": text,
                    "text": text + "\n" + normalized,
                }
            )


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    capture: _Capture = None  # 由 build_server 注入

    def log_message(self, *_args) -> None:  # 静默，避免污染测试输出
        return

    def _json(self, status: int, obj) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/__requests"):
            with self.capture.lock:
                items = list(self.capture.items)
            self._json(200, {"ok": True, "count": len(items), "items": items})
            return
        if self.path.startswith("/__health"):
            self._json(200, {"ok": True})
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw or b"{}")
        except Exception:  # noqa: BLE001
            payload = {"__unparsed__": True}

        if self.path.startswith("/__reset"):
            with self.capture.lock:
                self.capture.items.clear()
            self._json(200, {"ok": True})
            return
        if self.path.startswith("/__config"):
            if isinstance(payload, dict) and "reply" in payload:
                self.capture.reply = str(payload["reply"])
            if isinstance(payload, dict) and "fail_status" in payload:
                self.capture.fail_status = int(payload["fail_status"])
            self._json(200, {"ok": True, "reply": self.capture.reply})
            return

        self.capture.add(self.path, self.headers, raw, payload)

        if self.capture.fail_status:
            self._json(self.capture.fail_status, {"error": "mock failure"})
            return

        model = payload.get("model") or "mock-model"
        reply = self.capture.reply

        if payload.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            for piece in _split_chunks(reply):
                frame = {
                    "id": "mock-1",
                    "object": "chat.completion.chunk",
                    "model": model,
                    "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}],
                }
                self.wfile.write(("data: " + json.dumps(frame, ensure_ascii=False) + "\n\n").encode("utf-8"))
                self.wfile.flush()
            done = {
                "id": "mock-1",
                "object": "chat.completion.chunk",
                "model": model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            self.wfile.write(("data: " + json.dumps(done, ensure_ascii=False) + "\n\n").encode("utf-8"))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            self.close_connection = True
            return

        self._json(
            200,
            {
                "id": "mock-1",
                "object": "chat.completion",
                "model": model,
                "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )


def _split_chunks(text: str, size: int = 8):
    return [text[i : i + size] for i in range(0, len(text), size)] or [""]


def build_server(port: int = 0, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    """host 可传 0.0.0.0：用于"非回环地址但不是真实远程"的隐私测试。"""
    capture = _Capture()
    handler = type("MockHandler", (_Handler,), {"capture": capture})
    server = ThreadingHTTPServer((host, port), handler)
    server.capture = capture  # type: ignore[attr-defined]
    return server


class MockLLM:
    """可直接 with 使用的 mock 模型服务。"""

    def __init__(self, port: int = 0, reply: str = "（mock 回复）",
                 host: str = "127.0.0.1") -> None:
        self.server = build_server(port, host)
        self.capture = self.server.capture  # type: ignore[attr-defined]
        self.capture.reply = reply
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    # ---- 生命周期 ----
    def start(self) -> "MockLLM":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def __enter__(self) -> "MockLLM":
        return self.start()

    def __exit__(self, *_exc) -> None:
        self.stop()

    # ---- 属性 ----
    @property
    def port(self) -> int:
        return self.server.server_address[1]

    @property
    def base_url(self) -> str:
        return "http://127.0.0.1:%d" % self.port

    @property
    def requests(self):
        with self.capture.lock:
            return list(self.capture.items)

    def count(self) -> int:
        return len(self.requests)

    def reset(self) -> None:
        with self.capture.lock:
            self.capture.items.clear()

    def all_text(self) -> str:
        """所有出站请求的正文拼接（原始 + 归一化），用于断言某段文本是否被发送。"""
        return "\n".join(it.get("text") or it["raw"] for it in self.requests)

    def messages(self):
        """把所有请求里的 messages 展平成一个列表，便于断言 role/content。"""
        out = []
        for it in self.requests:
            body = it.get("body") or {}
            for m in body.get("messages") or []:
                if isinstance(m, dict):
                    out.append(m)
        return out

    def contains(self, needle: str) -> bool:
        return needle in self.all_text()

    def assert_absent(self, needle: str, where: str = "") -> None:
        if self.contains(needle):
            raise AssertionError("出站请求中出现了不该发送的内容：%r %s" % (needle, where))

    def assert_present(self, needle: str) -> None:
        if not self.contains(needle):
            raise AssertionError("出站请求中缺少预期内容：%r" % (needle,))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=9100)
    ap.add_argument("--reply", default="（mock 回复）")
    args = ap.parse_args()
    llm = MockLLM(port=args.port, reply=args.reply).start()
    print("mock LLM listening on %s" % llm.base_url)
    print("capture: GET %s/__requests" % llm.base_url)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        llm.stop()


if __name__ == "__main__":
    main()
