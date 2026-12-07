# -*- coding: utf-8 -*-
"""PWA 缓存泄漏风险修复验证（issue 231）。

两类可真跑、失败会红的断言：

A. 静态策略测试（解析 ``sw.js`` 文本，不依赖 node / 浏览器）：
   - ``/studio/``、``/understanding/`` 已归入 network-only 前缀集合；
   - 旧私有前缀（记忆 / 画像 / 主动理解 / 上下文 / 隐私 / 鉴权）没有被漏掉；
   - ``SW_VERSION`` 已从基线版本升级；
   - ``activate`` 里有"白名单保留壳缓存、删除其余旧 cache"的清理逻辑；
   - 私有 GET 在 fetch 分支里先于任何回写缓存的逻辑被 network-only 截走。

B. 真实 HTTP 头测试（隔离 appdir + 随机端口，绝不碰 8787）：
   - ``/profile/snapshot``、``/studio/modules``、``/studio/health``、``/understanding/state``
     的响应带 ``Cache-Control: no-store``；未登录 401 响应同样禁止存储。

账号隔离（A 注册 → 装模块 → B 看不到 / 404）由 ``tests/e2e/e2e_2_3.py --isolation``
覆盖，本文件不重复造轮子。
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import siu_test_support as S  # noqa: E402

ROOT = HERE.parent
SW_JS = ROOT / "sw.js"

BASELINE_VERSION = "siu-pwa-v1.0.4-u"
EXPECTED_VERSION = "siu-pwa-v2.3.1-1"


def _read_sw() -> str:
    return SW_JS.read_text(encoding="utf-8")


def _prefix_list(js: str) -> list[str]:
    m = re.search(r"const API_PREFIXES\s*=\s*\[(.*?)\]", js, re.S)
    if not m:
        return []
    return re.findall(r"'([^']+)'", m.group(1))


def _shell_assets(js: str) -> list[str]:
    m = re.search(r"const SHELL_ASSETS\s*=\s*\[(.*?)\]", js, re.S)
    if not m:
        return []
    return re.findall(r"'([^']+)'", m.group(1))


class SwPolicyStaticTest(unittest.TestCase):
    """A. 静态解析 sw.js 文本。"""

    @classmethod
    def setUpClass(cls):
        cls.js = _read_sw()
        cls.prefixes = _prefix_list(cls.js)

    def test_studio_and_understanding_are_network_only(self):
        self.assertIn("/studio/", self.prefixes, "Studio 前缀未进 network-only 集合")
        self.assertIn("/understanding/", self.prefixes, "主动理解前缀未进 network-only 集合")

    def test_existing_private_prefixes_retained(self):
        missing = [p for p in ("/memory/", "/profile/", "/proactive/",
                                "/context/", "/privacy/", "/auth/")
                   if p not in self.prefixes]
        self.assertEqual(missing, [], "既有私有前缀被漏掉：%s" % missing)

    def test_sw_version_bumped(self):
        m = re.search(r"SW_VERSION\s*=\s*'([^']+)'", self.js)
        self.assertIsNotNone(m, "未找到 SW_VERSION 定义")
        version = m.group(1)
        self.assertNotEqual(version, BASELINE_VERSION, "SW_VERSION 仍停留在基线版本")
        self.assertEqual(version, EXPECTED_VERSION, "SW_VERSION 与预期新版本不一致")

    def test_activate_clears_old_caches_whitelist_style(self):
        m = re.search(r"self\.addEventListener\('activate'.*?\}\);", self.js, re.S)
        self.assertIsNotNone(m, "未找到 activate 事件监听")
        body = m.group(0)
        self.assertIn("caches.keys()", body, "activate 未枚举现有 cache 名")
        self.assertIn("caches.delete(", body, "activate 没有删除旧 cache 的动作")
        self.assertIn("CACHE_WHITELIST", body, "activate 未使用白名单判定保留哪些 cache")
        self.assertIn("!CACHE_WHITELIST.has(key)", body,
                      "白名单外的 cache 未被过滤删除")

    def test_private_get_intercepted_before_cache_write(self):
        # network-only 分支必须出现在 fetch 处理器内任何 caches.open 回写之前；
        # 否则私人 GET 仍可能被"其余静态资源"分支写进壳缓存。
        m = re.search(r"self\.addEventListener\('fetch'.*", self.js, re.S)
        self.assertIsNotNone(m, "未找到 fetch 事件监听")
        body = m.group(0)
        api_branch = body.find("if (isApiPath(url.pathname)) return;")
        first_open = body.find("caches.open(SHELL_CACHE)")
        self.assertGreater(api_branch, 0, "fetch 处理器里没有 API network-only 早退分支")
        self.assertGreater(first_open, api_branch,
                           "私有前缀判定晚于缓存回写，私人 GET 仍可能被写入缓存")

    def test_no_private_path_in_shell_precache(self):
        shell = _shell_assets(self.js)
        leaked = [p for p in shell if any(p.startswith(x) for x in
                                           ("/studio/", "/understanding/", "/memory/",
                                            "/profile/", "/proactive/"))]
        self.assertEqual(leaked, [], "壳预缓存里混入了私有路径：%s" % leaked)


class PrivateResponseNoStoreTest(unittest.TestCase):
    """B. 真实隔离后端：私有 GET 响应必须带 no-store。"""

    @classmethod
    def setUpClass(cls):
        cls.store_dir = Path(tempfile.mkdtemp(prefix="siu_sw_db_"))
        os.environ["SIU_STUDIO_DB"] = str(cls.store_dir / "studio.db")
        cls.appdir = S.make_appdir()
        cls.port = S.free_port()
        cls.mod = S.load_module(cls.appdir, cls.port)
        cls.mod.notify_windows = lambda *a, **k: None
        cls.server = S.LiveServer(cls.mod, cls.port).__enter__()
        cls.user, cls.token = cls.server.register("SW策略甲", "T-1")

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)
        shutil.rmtree(cls.appdir, ignore_errors=True)
        shutil.rmtree(cls.store_dir, ignore_errors=True)
        os.environ.pop("SIU_STUDIO_DB", None)

    def _raw_get(self, path: str, token: str | None = None):
        req = urllib.request.Request(self.server.base + path,
                                     headers={"Accept": "application/json"})
        if token:
            req.add_header("X-SIU-Token", token)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}
        except urllib.error.HTTPError as e:
            return e.code, {k.lower(): v for k, v in e.headers.items()}

    def _assert_no_store(self, path: str, token: str | None, expect_status):
        code, headers = self._raw_get(path, token)
        self.assertIn(code, expect_status, "%s 状态码异常：%s" % (path, code))
        cc = headers.get("cache-control", "")
        self.assertIn("no-store", cc.lower(),
                      "%s 响应缺少 Cache-Control: no-store（实际：%r）" % (path, cc))

    def test_profile_snapshot_no_store(self):
        self._assert_no_store("/profile/snapshot", self.token, {200})

    def test_studio_modules_no_store(self):
        self._assert_no_store("/studio/modules", self.token, {200})

    def test_studio_health_no_store(self):
        self._assert_no_store("/studio/health", self.token, {200})

    def test_understanding_state_no_store(self):
        # 服务不可用时后端给 503；无论 200/503，响应头都必须禁止存储。
        self._assert_no_store("/understanding/state", self.token, {200, 503})

    def test_unauthenticated_private_get_no_store(self):
        self._assert_no_store("/profile/snapshot", None, {401})


if __name__ == "__main__":
    unittest.main(verbosity=2)
