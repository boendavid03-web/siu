# -*- coding: utf-8 -*-
"""SIU 2.3 Studio 路由层测试：真实 HTTP + 隔离实例 + 临时数据库。

覆盖：两阶段安装（预览 → token → 安装）、记录 CRUD、自然语言改字段后升级、
非破坏性回滚（旧记录仍可读、可再切回）、跨账号隔离、manifest 非法拒绝、
未带 token 拒绝、ui.js 可下载。

绝不触碰 8787 与仓库里的 studio_data：数据库路径由 SIU_STUDIO_DB 指到临时目录。
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import siu_test_support as support  # noqa: E402

PAPER_MANIFEST = {
    "id": "paper-manager",
    "name": "科研论文管理",
    "version": "0.1.0",
    "kind": "list",
    "board": "work",
    "description": "管理论文投稿进度",
    "schema": {
        "entity": "paper",
        "label": "论文",
        "fields": [
            {"key": "title", "label": "标题", "type": "text", "required": True, "max_len": 200},
            {"key": "venue", "label": "期刊/会议", "type": "text", "max_len": 80},
            {"key": "status", "label": "状态", "type": "enum",
             "options": ["撰写中", "已投稿", "已接收"], "default": "撰写中"},
            {"key": "submitted_on", "label": "投稿日期", "type": "date"},
        ],
    },
    "layout": {"components": [
        {"type": "section", "title": "录入"},
        {"type": "form", "entity": "paper", "fields": ["title", "venue", "status", "submitted_on"]},
        {"type": "section", "title": "论文列表"},
        {"type": "list", "entity": "paper", "fields": ["title", "venue", "status"]},
    ]},
}


class StudioRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.appdir = support.make_appdir()
        cls.store_dir = Path(tempfile.mkdtemp(prefix="siu_studio_db_"))
        os.environ["SIU_STUDIO_DB"] = str(cls.store_dir / "studio.db")
        cls.port = support.free_port()
        cls.mod = support.load_module(cls.appdir, cls.port, single_user=False)
        cls.live = support.LiveServer(cls.mod, cls.port)
        cls.live.__enter__()
        cls.user_a, cls.token_a = cls.live.register("甲同学", "T-1")
        cls.user_b, cls.token_b = cls.live.register("乙同学", "T-2")

    @classmethod
    def tearDownClass(cls):
        cls.live.__exit__(None, None, None)
        shutil.rmtree(cls.appdir, ignore_errors=True)
        shutil.rmtree(cls.store_dir, ignore_errors=True)
        os.environ.pop("SIU_STUDIO_DB", None)

    # ---------- 小工具 ----------
    def _preview(self, manifest=None, description=""):
        body = {}
        if manifest is not None:
            body["manifest"] = manifest
        if description:
            body["description"] = description
        return self.live.request("/studio/preview", method="POST", body=body, token=self.token_a)

    def _install(self, manifest=PAPER_MANIFEST):
        code, j = self._preview(manifest)
        self.assertEqual(code, 200, j)
        return self.live.request("/studio/install", method="POST",
                                 body={"plan_token": j["plan_token"], "manifest": j["manifest"]},
                                 token=self.token_a)

    def _ensure_installed(self):
        """用例之间共享同一个隔离实例，已装过就当成功。"""
        code, j = self._install()
        if code == 409:
            return
        self.assertEqual(code, 200, j)

    # ---------- 用例 ----------
    def test_01_health_and_ui_js(self):
        code, j = self.live.request("/studio/health", token=self.token_a)
        self.assertEqual(code, 200, j)
        self.assertTrue(j.get("ok"))
        self.assertEqual(j.get("version"), "2.3.0")
        code, raw = self.live.request("/studio/ui.js", token=self.token_a, raw=True)
        self.assertEqual(code, 200)
        self.assertIn(b"SIUStudio", raw)

    def test_02_requires_login(self):
        code, j = self.live.request("/studio/modules")
        self.assertEqual(code, 401, j)

    def test_03_preview_then_install(self):
        code, j = self._preview(PAPER_MANIFEST)
        self.assertEqual(code, 200, j)
        self.assertTrue(j["manifest"]["id"])
        self.assertTrue(j["plan_token"])
        self.assertTrue(any(c["name"] == "字段定义" and c["ok"] for c in j["checks"]))
        code, j2 = self.live.request("/studio/install", method="POST",
                                     body={"plan_token": j["plan_token"], "manifest": j["manifest"]},
                                     token=self.token_a)
        self.assertEqual(code, 200, j2)
        self.assertEqual(j2["module"]["id"], "paper-manager")
        code, j3 = self.live.request("/studio/modules", token=self.token_a)
        self.assertIn("paper-manager", [m["id"] for m in j3["items"]])

    def test_04_install_without_token_rejected(self):
        code, j = self.live.request("/studio/install", method="POST",
                                    body={"manifest": PAPER_MANIFEST}, token=self.token_a)
        self.assertEqual(code, 400, j)
        # 缺凭证与「凭证过期 / 内容不一致」要给不同提示，别都塞成一句
        self.assertEqual(j.get("code"), "plan_missing")
        code, j = self.live.request("/studio/install", method="POST",
                                    body={"plan_token": "expired-token",
                                          "manifest": PAPER_MANIFEST}, token=self.token_a)
        self.assertEqual(code, 400, j)
        self.assertEqual(j.get("code"), "plan_expired")
        code, j = self.live.request("/studio/install", method="POST",
                                    body={"plan_token": "x"}, token=self.token_a)
        self.assertEqual(code, 400, j)
        self.assertEqual(j.get("code"), "manifest_missing")

    def test_05_invalid_manifest_rejected(self):
        bad = dict(PAPER_MANIFEST)
        bad["version"] = "v1"
        code, j = self._preview(bad)
        self.assertEqual(code, 400, j)
        self.assertEqual(j.get("code"), "manifest_invalid")
        self.assertTrue(j.get("errors"))

        forbidden = dict(PAPER_MANIFEST)
        forbidden["user_id"] = "u_admin"
        code, j = self._preview(forbidden)
        self.assertEqual(code, 400, j)

    def test_06_record_crud(self):
        self._ensure_installed()
        code, j = self.live.request("/studio/modules/paper-manager/records", method="POST",
                                    body={"data": {"title": "Test Paper A", "venue": "CVPR",
                                                   "status": "已投稿",
                                                   "submitted_on": "2026-12-01"}},
                                    token=self.token_a)
        self.assertEqual(code, 200, j)
        rid = j["record"]["rid"]
        self.assertTrue(rid)

        code, j = self.live.request("/studio/modules/paper-manager/records?limit=10", token=self.token_a)
        self.assertEqual(code, 200, j)
        self.assertGreaterEqual(j["total"], 1)
        self.assertTrue(any(r["data"].get("title") == "Test Paper A" for r in j["items"]))

        # 缺必填 → 400 + 字段级错误
        code, j = self.live.request("/studio/modules/paper-manager/records", method="POST",
                                    body={"data": {"venue": "ICML"}}, token=self.token_a)
        self.assertEqual(code, 400, j)
        self.assertEqual(j.get("code"), "record_invalid")
        self.assertIn("title", j.get("field_errors") or {})

        code, j = self.live.request("/studio/modules/paper-manager/records/%s" % rid, method="POST",
                                    body={"data": {"status": "已接收"}}, token=self.token_a)
        self.assertEqual(code, 200, j)
        self.assertEqual(j["record"]["data"].get("status"), "已接收")

        code, j = self.live.request("/studio/modules/paper-manager/records/%s/delete" % rid,
                                    method="POST", body={}, token=self.token_a)
        self.assertEqual(code, 200, j)

    def test_07_revise_upgrade_rollback(self):
        self._ensure_installed()
        code, j = self.live.request("/studio/modules/paper-manager/records", method="POST",
                                    body={"data": {"title": "Keep Me", "status": "撰写中"}},
                                    token=self.token_a)
        self.assertEqual(code, 200, j)
        before = self.live.request("/studio/modules/paper-manager/records", token=self.token_a)[1]["total"]

        code, j = self.live.request("/studio/modules/paper-manager/revise", method="POST",
                                    body={"instruction": "加一个字段：笔记，长文本"}, token=self.token_a)
        self.assertEqual(code, 200, j)
        new = j["manifest"]
        self.assertTrue(any(f["key"] == "note" for f in new["schema"]["fields"]), new["schema"]["fields"])
        self.assertTrue(j["diff"], "diff 不能为空")
        self.assertNotEqual(new["version"], "0.1.0")

        code, j2 = self.live.request("/studio/modules/paper-manager/upgrade", method="POST",
                                     body={"plan_token": j["plan_token"], "manifest": new},
                                     token=self.token_a)
        self.assertEqual(code, 200, j2)
        upgraded = j2["module"]["version"]

        code, j3 = self.live.request("/studio/modules/paper-manager/versions", token=self.token_a)
        self.assertEqual(code, 200, j3)
        versions = [v["version"] for v in j3["items"]]
        self.assertIn("0.1.0", versions)
        self.assertIn(upgraded, versions)

        # 回滚到 0.1.0：非破坏 —— 记录仍在，版本历史仍在
        code, j4 = self.live.request("/studio/modules/paper-manager/rollback", method="POST",
                                     body={"version": "0.1.0"}, token=self.token_a)
        self.assertEqual(code, 200, j4)
        self.assertEqual(j4["current"], "0.1.0")
        self.assertFalse(any(f["key"] == "note" for f in j4["manifest"]["schema"]["fields"]))
        after = self.live.request("/studio/modules/paper-manager/records", token=self.token_a)[1]
        self.assertEqual(after["total"], before, "回滚后旧记录不能丢")
        self.assertTrue(any(r["data"].get("title") == "Keep Me" for r in after["items"]))
        self.assertIn(upgraded, [v["version"] for v in
                                 self.live.request("/studio/modules/paper-manager/versions",
                                                   token=self.token_a)[1]["items"]])

        # 再切回新版本
        code, j5 = self.live.request("/studio/modules/paper-manager/rollback", method="POST",
                                     body={"version": upgraded}, token=self.token_a)
        self.assertEqual(code, 200, j5)
        self.assertTrue(any(f["key"] == "note" for f in j5["manifest"]["schema"]["fields"]))

    def test_08_cross_user_isolation(self):
        code, j = self.live.request("/studio/modules", token=self.token_b)
        self.assertEqual(code, 200, j)
        self.assertNotIn("paper-manager", [m["id"] for m in j["items"]])

        code, j = self.live.request("/studio/modules/paper-manager", token=self.token_b)
        self.assertEqual(code, 404, j)

        code, j = self.live.request("/studio/modules/paper-manager/records", token=self.token_b)
        self.assertEqual(code, 404, j)

        code, j = self.live.request("/studio/modules/paper-manager/records", method="POST",
                                    body={"data": {"title": "越权写入"}}, token=self.token_b)
        self.assertEqual(code, 404, j)

        # 甲的记录数不因乙的失败请求而变化
        code, j = self.live.request("/studio/modules/paper-manager/records", token=self.token_a)
        self.assertFalse(any(r["data"].get("title") == "越权写入" for r in j["items"]))

    def test_09_toggle_and_delete(self):
        self._ensure_installed()
        code, j = self.live.request("/studio/modules/paper-manager/toggle", method="POST",
                                    body={"active": False}, token=self.token_a)
        self.assertEqual(code, 200, j)
        self.assertFalse(j["module"]["active"])
        code, j = self.live.request("/studio/modules/paper-manager/toggle", method="POST",
                                    body={"active": True}, token=self.token_a)
        self.assertTrue(j["module"]["active"])

    def test_10_description_to_manifest_preview(self):
        code, j = self._preview(description="我要管理科研论文：标题、期刊、状态、投稿日期")
        self.assertEqual(code, 200, j)
        fields = [f["key"] for f in j["manifest"]["schema"]["fields"]]
        self.assertIn("title", fields)
        self.assertGreaterEqual(len(fields), 3)


if __name__ == "__main__":
    unittest.main()
