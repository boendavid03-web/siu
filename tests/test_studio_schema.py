# -*- coding: utf-8 -*-
"""schema.py 校验本体单测：冻结契约 §1.6 拒绝清单 + record 类型/partial + diff + icon。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from siu_studio.schema import (  # noqa: E402
    DEFAULT_ICON,
    ManifestError,
    manifest_diff,
    validate_manifest,
    validate_record,
)


def _base_manifest() -> dict:
    return {
        "id": "paper-manager",
        "name": "科研论文管理",
        "version": "0.1.0",
        "kind": "list",
        "schema": {
            "entity": "paper",
            "label": "论文",
            "fields": [
                {"key": "title", "label": "标题", "type": "text",
                 "required": True, "max_len": 200, "default": ""},
                {"key": "venue", "label": "期刊/会议", "type": "text",
                 "required": False, "max_len": 80, "default": ""},
                {"key": "status", "label": "状态", "type": "enum",
                 "required": False,
                 "options": ["撰写中", "已投稿", "已接收"],
                 "default": "撰写中"},
                {"key": "submitted_on", "label": "投稿日期", "type": "date",
                 "required": False, "default": ""},
            ],
        },
    }


def _full_type_manifest() -> dict:
    return {
        "id": "type-check",
        "name": "类型校验",
        "version": "0.1.0",
        "kind": "list",
        "schema": {
            "entity": "item",
            "label": "条目",
            "fields": [
                {"key": "title", "type": "text", "required": True,
                 "max_len": 50},
                {"key": "body", "type": "long_text", "required": False},
                {"key": "score", "type": "number", "required": False,
                 "lo": 0, "hi": 100},
                {"key": "done", "type": "bool", "required": False},
                {"key": "status", "type": "enum", "required": False,
                 "options": ["a", "b"]},
                {"key": "day", "type": "date", "required": False},
                {"key": "moment", "type": "time", "required": False},
                {"key": "ref", "type": "entity_ref", "required": False},
            ],
        },
    }


class TestValidateManifestReject(unittest.TestCase):
    """§1.6 必须拒绝的情况，每类至少 1 例。"""

    # 1. 非 dict / 缺必填 / id 非法 / version 不是 x.y.z
    def test_reject_non_dict(self):
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest("not-a-dict")
        self.assertTrue(ctx.exception.errors)
        self.assertIn("dict", ctx.exception.errors[0])

    def test_reject_missing_required(self):
        raw = _base_manifest()
        del raw["id"]
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("id" in e for e in ctx.exception.errors))

    def test_reject_bad_id(self):
        raw = _base_manifest()
        raw["id"] = "Paper Manager"
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("id 非法" in e for e in ctx.exception.errors))

    def test_reject_bad_version(self):
        raw = _base_manifest()
        raw["version"] = "0.1"
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("version" in e for e in ctx.exception.errors))

    # 2. kind / 字段 type / 组件 type 不在白名单
    def test_reject_bad_kind(self):
        raw = _base_manifest()
        raw["kind"] = "grid"
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("kind" in e for e in ctx.exception.errors))

    def test_reject_bad_field_type(self):
        raw = _base_manifest()
        raw["schema"]["fields"][0]["type"] = "richtext"
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("type" in e for e in ctx.exception.errors))

    def test_reject_bad_component_type(self):
        raw = _base_manifest()
        raw["layout"] = {"components": [{"type": "iframe", "title": "x"}]}
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("组件" in e for e in ctx.exception.errors))

    # 3. 字段 key 重复；enum 无 options；number lo>hi；max_len 非正
    def test_reject_duplicate_field_key(self):
        raw = _base_manifest()
        raw["schema"]["fields"].append(
            {"key": "title", "type": "text", "max_len": 10})
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("重复" in e for e in ctx.exception.errors))

    def test_reject_enum_without_options(self):
        raw = _base_manifest()
        raw["schema"]["fields"][2].pop("options")
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("options" in e for e in ctx.exception.errors))

    def test_reject_number_lo_gt_hi(self):
        raw = _full_type_manifest()
        for f in raw["schema"]["fields"]:
            if f["key"] == "score":
                f["lo"], f["hi"] = 10, 1
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("lo" in e or "下界" in e for e in ctx.exception.errors))

    def test_reject_text_max_len_non_positive(self):
        raw = _base_manifest()
        raw["schema"]["fields"][0]["max_len"] = 0
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("max_len" in e for e in ctx.exception.errors))

    # 4. layout 引用不存在的字段或实体
    def test_reject_layout_unknown_field(self):
        raw = _base_manifest()
        raw["layout"] = {"components": [
            {"type": "form", "entity": "paper", "fields": ["nope"]}]}
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("不存在的字段" in e for e in ctx.exception.errors))

    def test_reject_layout_unknown_entity(self):
        raw = _base_manifest()
        raw["layout"] = {"components": [
            {"type": "list", "entity": "book", "fields": ["title"]}]}
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("不存在的实体" in e for e in ctx.exception.errors))

    # 5. permissions.network != none；tools 非空
    def test_reject_network_not_none(self):
        raw = _base_manifest()
        raw["permissions"] = {"network": "local"}
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("network" in e for e in ctx.exception.errors))

    def test_reject_tools_non_empty(self):
        raw = _base_manifest()
        raw["permissions"] = {"network": "none", "tools": ["shell"]}
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("tools" in e for e in ctx.exception.errors))

    # 6. 任意层级出现禁词键
    def test_reject_forbidden_key_nested(self):
        raw = _base_manifest()
        raw["meta"] = {"owner": {"uid": "u-1"}}
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        joined = " ".join(ctx.exception.errors)
        self.assertIn("owner", joined)
        self.assertIn("uid", joined)

    # 7. JSON 体积 > 64KB
    def test_reject_oversized(self):
        raw = _base_manifest()
        raw["description"] = "x" * (70 * 1024)
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("64KB" in e or "体积" in e
                             for e in ctx.exception.errors))

    # §1.1 icon：缺省 / 合法 / 超长 / 非字符串
    def test_icon_default_filled(self):
        out = validate_manifest(_base_manifest())
        self.assertEqual(out["icon"], DEFAULT_ICON)

    def test_icon_explicit_legal(self):
        raw = _base_manifest()
        raw["icon"] = "📝"
        out = validate_manifest(raw)
        self.assertEqual(out["icon"], "📝")

    def test_icon_too_long_rejected(self):
        raw = _base_manifest()
        raw["icon"] = "12345"
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("icon" in e for e in ctx.exception.errors))

    def test_icon_non_string_rejected(self):
        raw = _base_manifest()
        raw["icon"] = 123
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(raw)
        self.assertTrue(any("icon" in e for e in ctx.exception.errors))

    def test_valid_manifest_normalized(self):
        out = validate_manifest(_base_manifest())
        self.assertEqual(out["schema_version"], 1)
        self.assertEqual(out["board"], "work")
        self.assertEqual(out["author"], "user")
        self.assertEqual(out["min_siu_version"], "2.3.0")
        self.assertIn("components", out["layout"])
        self.assertEqual(out["permissions"]["network"], "none")
        self.assertEqual(out["permissions"]["tools"], [])


class TestValidateRecord(unittest.TestCase):
    def test_each_type_legal(self):
        manifest = validate_manifest(_full_type_manifest())
        data = {
            "title": "论文 A",
            "body": "摘要……",
            "score": 88,
            "done": True,
            "status": "a",
            "day": "2026-12-07",
            "moment": "09:30",
            "ref": "paper-1",
        }
        cleaned, errors = validate_record(manifest, data)
        self.assertEqual(errors, {})
        self.assertEqual(cleaned["title"], "论文 A")
        self.assertEqual(cleaned["score"], 88)

    def test_text_illegal_type(self):
        manifest = validate_manifest(_full_type_manifest())
        _, errors = validate_record(manifest, {"title": 123})
        self.assertIn("title", errors)

    def test_long_text_illegal_type(self):
        manifest = validate_manifest(_full_type_manifest())
        _, errors = validate_record(manifest, {"body": 5})
        self.assertIn("body", errors)

    def test_number_illegal_type_and_range(self):
        manifest = validate_manifest(_full_type_manifest())
        _, errors = validate_record(manifest, {"score": "nope"})
        self.assertIn("score", errors)
        _, errors2 = validate_record(manifest, {"score": 150})
        self.assertIn("score", errors2)

    def test_bool_illegal_type(self):
        manifest = validate_manifest(_full_type_manifest())
        _, errors = validate_record(manifest, {"done": "yes"})
        self.assertIn("done", errors)

    def test_enum_not_in_options(self):
        manifest = validate_manifest(_full_type_manifest())
        _, errors = validate_record(manifest, {"status": "z"})
        self.assertIn("status", errors)

    def test_date_illegal(self):
        manifest = validate_manifest(_full_type_manifest())
        _, errors = validate_record(manifest, {"day": "2026/12/07"})
        self.assertIn("day", errors)

    def test_time_illegal(self):
        manifest = validate_manifest(_full_type_manifest())
        _, errors = validate_record(manifest, {"moment": "25:00"})
        self.assertIn("moment", errors)

    def test_entity_ref_illegal(self):
        manifest = validate_manifest(_full_type_manifest())
        _, errors = validate_record(manifest, {"ref": 0})
        self.assertIn("ref", errors)

    def test_required_missing_non_partial(self):
        manifest = validate_manifest(_full_type_manifest())
        _, errors = validate_record(manifest, {})
        self.assertIn("title", errors)

    def test_partial_skips_missing_required(self):
        manifest = validate_manifest(_full_type_manifest())
        cleaned, errors = validate_record(
            manifest, {"status": "b"}, partial=True)
        self.assertEqual(errors, {})
        self.assertEqual(cleaned, {"status": "b"})

    def test_unknown_field_dropped(self):
        manifest = validate_manifest(_full_type_manifest())
        cleaned, errors = validate_record(
            manifest, {"title": "x", "hack": 1})
        self.assertNotIn("hack", cleaned)
        self.assertEqual(errors, {})

    def test_text_over_max_len(self):
        manifest = validate_manifest(_full_type_manifest())
        _, errors = validate_record(manifest, {"title": "字" * 51})
        self.assertIn("title", errors)


class TestManifestDiff(unittest.TestCase):
    def test_add_field(self):
        old = validate_manifest(_base_manifest())
        new = validate_manifest(_base_manifest())
        new["schema"]["fields"].append(
            {"key": "note", "type": "text", "max_len": 50})
        diffs = manifest_diff(old, new)
        adds = [d for d in diffs if d["kind"] == "add"]
        self.assertTrue(any(d["path"] == "schema.fields.note" for d in adds))

    def test_remove_field(self):
        old = validate_manifest(_base_manifest())
        new = validate_manifest(_base_manifest())
        new["schema"]["fields"] = [
            f for f in new["schema"]["fields"] if f["key"] != "venue"]
        diffs = manifest_diff(old, new)
        removes = [d for d in diffs if d["kind"] == "remove"]
        self.assertTrue(any(d["path"] == "schema.fields.venue" for d in removes))

    def test_change_field(self):
        old = validate_manifest(_base_manifest())
        new = validate_manifest(_base_manifest())
        for f in new["schema"]["fields"]:
            if f["key"] == "title":
                f["label"] = "论文标题"
        diffs = manifest_diff(old, new)
        changes = [d for d in diffs if d["kind"] == "change"]
        self.assertTrue(any(d["path"] == "schema.fields.title" for d in changes))


if __name__ == "__main__":
    unittest.main()
