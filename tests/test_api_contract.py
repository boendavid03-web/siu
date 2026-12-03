# -*- coding: utf-8 -*-
"""F1 契约测试：机器可读契约必须与源码一致。

- implemented 的路径必须在 siu_deepseek_proxy.py 里真实存在路由字符串；
- planned 的路径不得出现在源码里（否则就应该升级为 implemented）；
- 每个端点必须有 method / path / status。
以后前端 Agent 只信这份 JSON，不再从过时文档猜接口。
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTRACT = ROOT / "docs" / "api_contract_2_1.json"
SOURCE = (ROOT / "siu_deepseek_proxy.py").read_text(encoding="utf-8", errors="replace")


class ApiContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = json.loads(CONTRACT.read_text(encoding="utf-8"))

    def test_every_implemented_route_exists(self):
        for ep in self.doc["endpoints"]:
            self.assertEqual(ep["status"], "implemented", ep)
            needle = '"%s"' % ep["path"]
            self.assertIn(needle, SOURCE, "%s 在源码中不存在" % ep["path"])

    def test_planned_routes_are_not_in_source(self):
        for ep in self.doc["planned"]:
            self.assertNotIn('path == "%s"' % ep["path"], SOURCE,
                             "%s 已实现，请从 planned 移到 endpoints" % ep["path"])

    def test_required_fields(self):
        for ep in self.doc["endpoints"]:
            self.assertIn(ep["method"], ("GET", "POST"))
            self.assertTrue(ep["path"].startswith("/"))
            self.assertIn(ep["auth"], ("none", "optional", "session"))

    def test_21_core_routes_present(self):
        paths = {ep["path"] for ep in self.doc["endpoints"]}
        for p in ("/memory/usage", "/profile/deny", "/profile/suppress",
                  "/proactive/unmute", "/privacy/settings", "/export/bundle",
                  "/import/bundle", "/context/preview"):
            self.assertIn(p, paths)


if __name__ == "__main__":
    unittest.main()
