# -*- coding: utf-8 -*-
"""Phase 0 端到端测试支撑：把后端复制到临时目录、独立端口起一个实例。

关键点：后端所有路径都是 `Path(__file__).parent / xxx`，所以复制到临时目录后
它只会读写临时目录里的数据，绝不会碰到真实实例（8787）和真实用户数据。
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import socket
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 2.1：认知层被拆成多个模块，复制树必须完整，否则用例会静默降级
# （不过滤、无上下文、记忆接口 503），把失败伪装成通过。
COPY_FILES = (
    "siu_deepseek_proxy.py", "siu_markers.py", "siu_privacy.py",
    "siu_privacy_settings.py", "siu_user_model.py", "siu_proactive.py",
    "siu_demo.py", "siu_demo_seed.py",
    "SIU对话原型.html", "personas.json",
)
COPY_DIRS = ("siu_memory", "siu_context", "siu_understanding", "siu_agent", "alpha_ui",
             "siu_studio", "studio_ui")


def _copy_ignore(_dir, names):
    return [n for n in names if n == "__pycache__" or n.endswith(".pyc")]


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def make_appdir() -> Path:
    d = Path(tempfile.mkdtemp(prefix="siu_p0_"))
    for name in COPY_FILES:
        src = ROOT / name
        if src.exists():
            shutil.copy2(src, d / name)
    for name in COPY_DIRS:
        src = ROOT / name
        if src.is_dir():
            shutil.copytree(src, d / name, ignore=_copy_ignore)
    (d / "siu_invites.json").write_text(json.dumps({"codes": {
        "T-1": {"used": False},
        "T-2": {"used": False},
        "T-3": {"used": False},
    }}), encoding="utf-8")
    return d


def load_module(appdir: Path, port: int, single_user: bool = False):
    """在隔离目录里加载后端模块（不启动线程、不进入 main）。

    默认按**多账号模式**加载（SIU_SINGLE_USER=0），这样 Phase 0 的鉴权用例仍然在
    验证真正的登录门；需要验证单用户旁路时显式传 single_user=True。
    """
    import os
    os.environ["SIU_PROXY_PORT"] = str(port)
    os.environ["SIU_SINGLE_USER"] = "1" if single_user else "0"
    name = "siu_proxy_p0_%d" % port
    spec = importlib.util.spec_from_file_location(name, appdir / "siu_deepseek_proxy.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class LiveServer:
    """在线程里跑真实 HTTP 服务，测试结束关掉。"""

    def __init__(self, mod, port):
        self.mod = mod
        self.port = port
        self.srv = mod.ThreadingHTTPServer(("127.0.0.1", port), mod.Handler)
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)

    def __enter__(self):
        self.t.start()
        return self

    def __exit__(self, *exc):
        self.srv.shutdown()
        self.srv.server_close()

    @property
    def base(self):
        return "http://127.0.0.1:%d" % self.port

    def request(self, path, *, method="GET", body=None, token=None, raw=False, headers=None):
        data = None
        hdrs = dict(headers or {})
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if token:
            hdrs["X-SIU-Token"] = token
        # 路径里的中文查询参数需要百分号编码（http.client 只接受 ASCII 请求行）
        from urllib.parse import quote
        safe = path if path.isascii() else quote(path, safe="/?=&:")
        req = urllib.request.Request(self.base + safe, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                payload = resp.read()
                if raw:
                    return resp.status, payload
                return resp.status, json.loads(payload.decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            payload = e.read()
            try:
                return e.code, json.loads(payload.decode("utf-8") or "{}")
            except json.JSONDecodeError:
                return e.code, {"raw": payload[:200].decode("utf-8", "replace")}

    def register(self, name, invite):
        code, j = self.request("/auth/register", method="POST",
                               body={"name": name, "invite_code": invite})
        assert code == 200 and j.get("ok"), (code, j)
        return j["user"], j["token"]
