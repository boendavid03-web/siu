# -*- coding: utf-8 -*-
"""P18：旧后端兼容路径不能改写用户操作语义。

静态断言前端源码：
- 禁止参与只走 /memory/usage，不再回退 /memory/delete|restore；
- 否认只走 /profile/deny，不再回退 /profile/delete + 本地账本；
- 永久静音只走 permanent=true，不再用 3650 天近似；
- 后端不支持时给出升级提示，而不是偷偷改语义。
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parent.parent / "SIU对话原型.html"


class FrontendCompatTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = HTML.read_text(encoding="utf-8")

    def test_usage_has_no_soft_delete_fallback(self):
        self.assertIn("/memory/usage", self.html)
        self.assertNotIn("旧版兼容：走 /memory/delete", self.html)
        self.assertNotIn("旧版兼容：走 /memory/restore", self.html)
        self.assertIn("缺少 /memory/usage", self.html)

    def test_deny_has_no_local_ledger_fallback(self):
        self.assertIn("/profile/deny", self.html)
        self.assertNotIn("仅本机账本兜底", self.html)
        self.assertIn("缺少 /profile/deny", self.html)

    def test_permanent_mute_has_no_3650_day_fake(self):
        self.assertNotIn("days: 3650", self.html)
        self.assertIn("permanent: true", self.html)
        self.assertIn("缺少 permanent", self.html)

    def test_dimension_suppress_fallback_is_honest(self):
        self.assertIn("/profile/suppress", self.html)
        self.assertNotIn("已先在本机", self.html)
        self.assertIn("缺少 /profile/suppress", self.html)

    def test_delete_and_restore_still_mean_lifecycle(self):
        # 删除记忆本身仍保留（生命周期操作），但不再被当成"禁止参与"。
        self.assertIn("'/memory/delete'", self.html)
        self.assertIn("'/memory/restore'", self.html)
        self.assertIn("已删除，可在已删除里恢复", self.html)


if __name__ == "__main__":
    unittest.main()
