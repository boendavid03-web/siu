# -*- coding: utf-8 -*-
"""manifest.py 转发层冒烟测试：老导入路径符号齐全、行为委托到 schema.py。

校验本体的完整用例见 test_studio_schema.py；本文件只保证
``from siu_studio.manifest import ...`` 与 ``from siu_studio import ...`` 不碎。
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import siu_studio  # noqa: E402
from siu_studio import manifest  # noqa: E402
from siu_studio.manifest import (  # noqa: E402
    ALLOWED_COMPONENTS,
    ALLOWED_FIELD_TYPES,
    ALLOWED_KINDS,
    FORBIDDEN_KEYS,
    MANIFEST_VERSION,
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
                 "required": True, "max_len": 200},
                {"key": "status", "label": "状态", "type": "enum",
                 "options": ["撰写中", "已投稿"]},
            ],
        },
    }


class TestForwardExports(unittest.TestCase):
    def test_symbols_exposed_on_module(self):
        self.assertIs(manifest.ManifestError, ManifestError)
        self.assertTrue(callable(manifest.validate_manifest))
        self.assertTrue(callable(manifest.validate_record))
        self.assertTrue(callable(manifest.manifest_diff))
        self.assertEqual(MANIFEST_VERSION, 1)
        self.assertIn("text", ALLOWED_FIELD_TYPES)
        self.assertIn("list", ALLOWED_KINDS)
        self.assertIn("form", ALLOWED_COMPONENTS)
        self.assertIn("eval", FORBIDDEN_KEYS)

    def test_symbols_exposed_on_package(self):
        self.assertIs(siu_studio.ManifestError, ManifestError)
        self.assertIs(siu_studio.validate_manifest, validate_manifest)
        self.assertIs(siu_studio.validate_record, validate_record)
        self.assertIs(siu_studio.manifest_diff, manifest_diff)
        self.assertEqual(siu_studio.__version__, "2.3.0")

    def test_valid_manifest_passes_through(self):
        out = validate_manifest(_base_manifest())
        self.assertEqual(out["id"], "paper-manager")
        self.assertEqual(out["icon"], "▦")

    def test_reject_raises_manifest_error(self):
        bad = _base_manifest()
        bad["version"] = "v1"
        with self.assertRaises(ManifestError) as ctx:
            validate_manifest(bad)
        self.assertTrue(ctx.exception.errors)
        self.assertEqual(ctx.exception.code, "manifest_invalid")
        self.assertEqual(ctx.exception.fields, {})

    def test_validate_record_returns_tuple(self):
        manifest = validate_manifest(_base_manifest())
        cleaned, errors = validate_record(manifest, {"title": "x"})
        self.assertEqual(errors, {})
        self.assertEqual(cleaned["title"], "x")

    def test_manifest_diff_runs(self):
        old = validate_manifest(_base_manifest())
        new = validate_manifest(_base_manifest())
        new["name"] = "改名后的清单"
        diffs = manifest_diff(old, new)
        self.assertTrue(any(d["kind"] == "change" for d in diffs))


if __name__ == "__main__":
    unittest.main()
