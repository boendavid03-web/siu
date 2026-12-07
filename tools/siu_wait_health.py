# -*- coding: utf-8 -*-
"""等后端健康检查通过（仅标准库，回环地址不走代理）。

用法：python tools/siu_wait_health.py [端口] [最多秒数]
退出码 0 = 真的是 SIU 且 /health 200；1 = 超时。
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request

_PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8787
_SECONDS = int(sys.argv[2]) if len(sys.argv) > 2 else 30
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def main() -> int:
    for _ in range(max(1, _SECONDS)):
        try:
            with _OPENER.open("http://127.0.0.1:%d/health" % _PORT, timeout=2) as resp:
                data = json.loads(resp.read().decode("utf-8") or "{}")
            if data.get("ok") and ("key_configured" in data):
                return 0
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.5)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
