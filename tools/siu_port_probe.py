# -*- coding: utf-8 -*-
"""端口探测（仅标准库）：给出可复用端口或第一个空闲端口。

用法：python tools/siu_port_probe.py [起始端口] [尝试个数]
输出：``REUSE 8790`` / ``USE 8791`` / ``NONE``
"""
from __future__ import annotations

import json
import socket
import sys
import urllib.request

_START = int(sys.argv[1]) if len(sys.argv) > 1 else 8787
_TRIES = int(sys.argv[2]) if len(sys.argv) > 2 else 20
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 回环地址绝不过代理


def _is_siu(port: int) -> bool:
    try:
        with _OPENER.open("http://127.0.0.1:%d/health" % port, timeout=2) as resp:
            data = json.loads(resp.read().decode("utf-8") or "{}")
        return bool(data.get("ok")) and ("key_configured" in data)
    except Exception:  # noqa: BLE001
        return False


def _port_free(port: int) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def main() -> int:
    for port in range(_START, _START + _TRIES):
        if _port_free(port):
            print("USE %d" % port)
            return 0
        if _is_siu(port):
            print("REUSE %d" % port)
            return 0
    print("NONE")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
