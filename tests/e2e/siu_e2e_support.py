# -*- coding: utf-8 -*-
"""SIU 2.1 前端 E2E 支撑：隔离后端实例 + 假模型 + 真实 Chromium（CDP）。

隔离原则：
- 把后端源码复制到临时目录再启动，所有数据只写在临时目录；
- 随机端口，绝不碰 127.0.0.1:8787 与真实用户数据；
- 模型地址由进程环境固定为假模型服务，测试期间不可回退。
"""
from __future__ import annotations

import json
import os
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BACKEND = Path(os.environ.get("SIU_BACKEND_ROOT", REPO))
FRONT = Path(os.environ.get("SIU_FRONT_ROOT", REPO))
CHROME = os.environ.get("SIU_CHROME") or (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    if os.name == "nt" else
    (shutil.which("chromium") or shutil.which("chromium-browser")
     or shutil.which("google-chrome") or "chromium"))


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _safe_path(path: str) -> str:
    if path.isascii():
        return path
    from urllib.parse import quote
    return quote(path, safe="/?=&:")


def prepare_appdir() -> Path:
    """把后端 + 前端产物复制到独立临时目录。"""
    d = Path(tempfile.mkdtemp(prefix="siu_e2e_app_"))
    for p in BACKEND.glob("*.py"):
        shutil.copy2(p, d / p.name)
    for name in ("personas.json",):
        src = BACKEND / name
        if src.exists():
            shutil.copy2(src, d / name)
    for pkg in ("siu_memory", "siu_context", "siu_understanding",
                "siu_agent", "alpha_ui", "siu_studio", "studio_ui", "icons"):
        src = BACKEND / pkg
        if src.exists():
            shutil.copytree(src, d / pkg, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("SIU对话原型.html", "sw.js", "manifest.webmanifest", "studio_ui.js"):
        src = FRONT / name
        if src.exists():
            shutil.copy2(src, d / name)
    (d / "siu_invites.json").write_text(json.dumps({"codes": {}}), encoding="utf-8")
    return d


class Backend:
    def __init__(self, llm_base: str, port: int | None = None, appdir: Path | None = None):
        self.appdir = appdir or prepare_appdir()
        self.port = port or free_port()
        self.llm_base = llm_base
        self.proc = None
        self.log = self.appdir / "backend.log"

    @property
    def base(self) -> str:
        return "http://127.0.0.1:%d" % self.port

    def start(self) -> "Backend":
        env = os.environ.copy()
        env.update({
            "SIU_PROXY_PORT": str(self.port),
            "SIU_SINGLE_USER": "1",
            "SIU_LLM_PROVIDER": "ollama",
            "SIU_LLM_BASE_URL": self.llm_base,
            "SIU_LLM_MODEL": "mock-model",
            "SIU_LLM_API_KEY": "mock-key",
            # 测试环境不许出站真实模型：人格面板固定用进程内规则演示模型
            "SIU_PERSONA_LLM": "0",
            "SIU_STUDIO_LLM": "0",
            "SIU_ALPHA_DIR": str(self.appdir / "alpha_demo"),
            "PYTHONIOENCODING": "utf-8",
        })
        fh = open(self.log, "a", encoding="utf-8")
        self.proc = subprocess.Popen([sys.executable, "siu_deepseek_proxy.py"],
                                     cwd=str(self.appdir), env=env,
                                     stdout=fh, stderr=subprocess.STDOUT)
        deadline = time.time() + 40
        while time.time() < deadline:
            try:
                code, _ = self.req("/health")
                if code == 200:
                    return self
            except Exception:  # noqa: BLE001
                pass
            if self.proc.poll() is not None:
                raise RuntimeError("backend exited early:\n" + self.log.read_text(encoding="utf-8", errors="replace")[-4000:])
            time.sleep(0.4)
        raise RuntimeError("backend not ready in 40s:\n" + self.log.read_text(encoding="utf-8", errors="replace")[-4000:])

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def restart(self):
        self.stop()
        time.sleep(0.5)
        self.start()

    def req(self, path: str, method: str = "GET", body=None, timeout: float = 30):
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + _safe_path(path), data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw.decode("utf-8") or "{}")
            except Exception:  # noqa: BLE001
                return e.code, {"raw": raw[:300].decode("utf-8", "replace")}


class Browser:
    """真实 Chrome + CDP（headless=new），只做真实 DOM 操作与真实 fetch。"""

    def __init__(self, profile_dir: Path | None = None):
        self.port = free_port()
        self.profile = str(profile_dir or Path(tempfile.mkdtemp(prefix="siu_e2e_chrome_")))
        self.proc = subprocess.Popen(
            [CHROME, "--headless=new", "--disable-gpu", "--no-proxy-server",
             "--no-first-run", "--no-default-browser-check",
             "--remote-allow-origins=*",
             f"--remote-debugging-port={self.port}",
             f"--user-data-dir={self.profile}", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        import websocket  # websocket-client
        deadline = time.time() + 40
        page = None
        while time.time() < deadline:
            try:
                targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json", timeout=3))
                pages = [t for t in targets if t.get("type") == "page"]
                if pages:
                    page = pages[0]
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.4)
        if not page:
            raise RuntimeError("chrome devtools not ready")
        self.ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=30)
        self._id = 0
        self.send("Page.enable")
        self.send("Runtime.enable")
        self.send("Log.enable")

    def send(self, method: str, params=None):
        self._id += 1
        self.ws.send(json.dumps({"id": self._id, "method": method, "params": params or {}}))
        while True:
            data = json.loads(self.ws.recv())
            if data.get("id") == self._id:
                if "error" in data:
                    raise RuntimeError("CDP %s failed: %s" % (method, data["error"]))
                return data.get("result") or {}

    def ev(self, script: str, await_promise: bool = True, timeout: float = 30):
        res = self.send("Runtime.evaluate", {
            "expression": script, "returnByValue": True,
            "awaitPromise": await_promise, "userGesture": True})
        box = res.get("result") or {}
        if box.get("subtype") == "error" or res.get("exceptionDetails"):
            raise RuntimeError("JS error: %s | %s" % (
                (res.get("exceptionDetails") or {}).get("text"),
                (box.get("description") or "")[:500]))
        return box.get("value")

    def nav(self, url: str, wait: float = 3.0):
        self.send("Page.navigate", {"url": url})
        time.sleep(wait)

    def reload(self, wait: float = 3.0):
        self.send("Page.reload", {"ignoreCache": True})
        time.sleep(wait)

    def close(self):
        try:
            self.proc.terminate()
            self.proc.wait(timeout=8)
        except Exception:  # noqa: BLE001
            try:
                self.proc.kill()
            except Exception:  # noqa: BLE001
                pass


def wait_js(browser: Browser, script: str, timeout: float = 20, interval: float = 0.3):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            last = browser.ev(script)
            if last:
                return last
        except Exception as e:  # noqa: BLE001
            last = "err: %s" % e
        time.sleep(interval)
    return last
