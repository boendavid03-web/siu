# -*- coding: utf-8 -*-
"""SIU 2.3 Studio · 修改线单测（editor.py）。

覆盖：加字段（长文本 / 单选 enum / 笔记→note / 标签→tag）、删字段、改必填、
改名、无法识别指令原样返回、版本号 +1、layout 同步、llm 失败降级、compute_diff。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from siu_studio import editor, templates  # noqa: E402
from siu_studio.manifest import validate_manifest  # noqa: E402


def _base() -> dict:
    return templates.match_template("论文投稿")


class ReviseEditorTest(unittest.TestCase):
    # ---------- 加字段 ----------

    def test_add_field_long_text_layout_synced(self):
        base = _base()
        out = editor.revise_manifest(base, "加一个字段：备注（长文本）")
        new_field = next(f for f in out["schema"]["fields"] if f["label"] == "备注")
        self.assertEqual(new_field["type"], "long_text")
        for comp in out["layout"]["components"]:
            if comp["type"] in ("form", "list"):
                self.assertIn(new_field["key"], comp["fields"])
        self.assertEqual(out["version"], "0.1.1")
        self.assertEqual(len(base["schema"]["fields"]), 4, "原对象不得被原地修改")
        validate_manifest(out)

    def test_add_enum_field(self):
        base = _base()
        out = editor.revise_manifest(base, "加一个字段：优先级（单选高,中,低）")
        f = next(x for x in out["schema"]["fields"] if x["label"] == "优先级")
        self.assertEqual(f["type"], "enum")
        self.assertEqual(f["options"], ["高", "中", "低"])
        validate_manifest(out)

    def test_add_note_field_maps_to_note_key(self):
        base = _base()
        out = editor.revise_manifest(base, "加一个字段：笔记，长文本")
        new_field = next(f for f in out["schema"]["fields"] if f["label"] == "笔记")
        self.assertEqual(new_field["key"], "note")
        self.assertEqual(new_field["type"], "long_text")
        for comp in out["layout"]["components"]:
            if comp["type"] in ("form", "list"):
                self.assertIn("note", comp["fields"])
        validate_manifest(out)

    def test_add_tag_field_maps_to_tag_key(self):
        base = _base()
        out = editor.revise_manifest(base, "加一个字段：标签")
        new_field = next(f for f in out["schema"]["fields"] if f["label"] == "标签")
        self.assertEqual(new_field["key"], "tag")
        for comp in out["layout"]["components"]:
            if comp["type"] in ("form", "list"):
                self.assertIn("tag", comp["fields"])
        validate_manifest(out)

    # ---------- 删 / 改必填 / 改名 ----------

    def test_delete_field(self):
        base = _base()
        out = editor.revise_manifest(base, "删掉字段 venue")
        keys = [f["key"] for f in out["schema"]["fields"]]
        self.assertNotIn("venue", keys)
        for comp in out["layout"]["components"]:
            if comp["type"] in ("form", "list"):
                self.assertNotIn("venue", comp["fields"])
        self.assertEqual(out["version"], "0.1.1")
        validate_manifest(out)

    def test_set_required(self):
        base = _base()
        out = editor.revise_manifest(base, "把 venue 改成必填")
        f = next(x for x in out["schema"]["fields"] if x["key"] == "venue")
        self.assertTrue(f["required"])

    def test_rename_field(self):
        base = _base()
        out = editor.revise_manifest(base, "把 title 改名为论文标题")
        f = next(x for x in out["schema"]["fields"] if x["key"] == "title")
        self.assertEqual(f["label"], "论文标题")

    def test_unrecognized_returns_copy(self):
        base = _base()
        out = editor.revise_manifest(base, "帮我分析一下最近的心情和天气")
        self.assertEqual(out, base)
        self.assertEqual(out["version"], base["version"])
        self.assertIsNot(out, base)

    # ---------- 版本号 ----------

    def test_bump_version(self):
        self.assertEqual(editor.bump_version("0.1.0"), "0.1.1")
        self.assertEqual(editor.bump_version("1.2.3"), "1.2.4")
        self.assertEqual(editor.bump_version("bad"), "0.1.0")
        self.assertEqual(editor.bump_version(None), "0.1.0")

    # ---------- LLM 降级 ----------

    def test_llm_failure_still_applies_local_rule(self):
        base = _base()
        out = editor.revise_manifest(base, "加一个字段：备注（长文本）",
                                     llm=lambda p: "broken json")
        self.assertIn("备注", [f["label"] for f in out["schema"]["fields"]])
        validate_manifest(out)

    def test_llm_raises_returns_original(self):
        base = _base()

        def boom(prompt: str) -> str:
            raise RuntimeError("x")

        out = editor.revise_manifest(base, "随便聊聊", llm=boom)
        self.assertEqual(out, base)

    # ---------- diff ----------

    def test_compute_diff_reports_added_field(self):
        base = _base()
        out = editor.revise_manifest(base, "加一个字段：标签")
        diff = editor.compute_diff(base, out)
        added = [d for d in diff if d["kind"] == "add"]
        self.assertTrue(any(d["path"] == "schema.fields.tag" for d in added), diff)


if __name__ == "__main__":
    unittest.main(verbosity=2)
