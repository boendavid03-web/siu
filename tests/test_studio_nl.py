# -*- coding: utf-8 -*-
"""SIU 2.3 Studio · B 生成线单测（templates.py / nl.py）。

覆盖：
- 5 个内置模板各自命中且过校验；自然语言变体关键词可命中
- 未命中模板走 generic_manifest（2–8 个字段，过校验）
- describe_to_manifest 无 llm / 假 llm 四条路径（合法 JSON、围栏 JSON、坏 JSON、抛异常）
- revise_manifest：加字段（长文本 / 单选 enum）、删字段、改必填、改名、
  无法识别指令原样返回；版本号 patch +1；layout 跟随补字段
- manifest_from_llm_text 剥围栏 / 坏文本返回 None
"""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from siu_studio import nl, templates  # noqa: E402
from siu_studio.manifest import validate_manifest  # noqa: E402


def _field_map(manifest: dict) -> dict[str, dict]:
    return {f["key"]: f for f in manifest["schema"]["fields"]}


class TemplateMatchTest(unittest.TestCase):
    CASES = [
        ("帮我管理论文投稿进度，记录期刊和 SCI paper", "paper-manager",
         {"title", "venue", "status", "submitted_on"}),
        ("我想做一个读书清单，记录阅读过的书", "reading-list",
         {"title", "author", "status", "started_on"}),
        ("健身打卡，每天锻炼记录", "fitness-checkin",
         {"date", "exercise", "duration", "done"}),
        ("记账，记录每笔账单花费", "expense-ledger",
         {"amount", "category", "note", "spent_on"}),
        ("面试追踪，跟踪求职和 offer", "interview-tracker",
         {"company", "position", "status", "scheduled_at", "notes"}),
    ]

    def test_five_templates_hit_and_valid(self):
        for desc, tid, expected_keys in self.CASES:
            with self.subTest(desc=desc):
                m = templates.match_template(desc)
                self.assertIsNotNone(m, f"未命中模板：{desc}")
                self.assertEqual(m["id"], tid)
                self.assertEqual(
                    {f["key"] for f in m["schema"]["fields"]}, expected_keys)
                # 二次校验仍合法
                validate_manifest(m)

    def test_paper_template_contract(self):
        m = templates.match_template("论文投稿管理")
        self.assertEqual(m["board"], "work")
        fmap = _field_map(m)
        self.assertEqual(fmap["status"]["type"], "enum")
        self.assertEqual(fmap["status"]["options"], ["撰写中", "已投稿", "已接收"])
        self.assertEqual(fmap["submitted_on"]["type"], "date")
        # 标签是中文
        self.assertEqual(fmap["title"]["label"], "标题")
        # layout 里有 form + list
        comp_types = [c["type"] for c in m["layout"]["components"]]
        self.assertIn("form", comp_types)
        self.assertIn("list", comp_types)

    def test_keyword_variants(self):
        variants = [
            ("论文管理", "paper-manager"),
            ("投稿进度", "paper-manager"),
            ("期刊追踪", "paper-manager"),
            ("SCI 写作", "paper-manager"),
            ("paper list", "paper-manager"),
            ("健身打卡", "fitness-checkin"),
            ("锻炼记录", "fitness-checkin"),
            ("运动打卡", "fitness-checkin"),
            ("记账", "expense-ledger"),
            ("账单", "expense-ledger"),
            ("花费记录", "expense-ledger"),
            ("阅读清单", "reading-list"),
            ("读书计划", "reading-list"),
            ("书单", "reading-list"),
            ("面试安排", "interview-tracker"),
            ("求职进度", "interview-tracker"),
            ("offer 跟踪", "interview-tracker"),
        ]
        for text, tid in variants:
            with self.subTest(text=text):
                m = templates.match_template(text)
                self.assertIsNotNone(m, f"变体未命中：{text}")
                self.assertEqual(m["id"], tid)

    def test_template_by_id(self):
        self.assertEqual(templates.template_by_id("paper-manager")["id"],
                         "paper-manager")
        self.assertIsNone(templates.template_by_id("no-such-template"))

    def test_generic_fallback(self):
        m = templates.generic_manifest("记录家里绿植，浇水，光照，施肥")
        keys = [f["key"] for f in m["schema"]["fields"]]
        self.assertGreaterEqual(len(keys), 2)
        self.assertLessEqual(len(keys), 8)
        self.assertEqual(len(keys), len(set(keys)))
        validate_manifest(m)

    def test_generic_too_few_tokens(self):
        m = templates.generic_manifest("只有一个词")
        self.assertGreaterEqual(len(m["schema"]["fields"]), 2)
        validate_manifest(m)


class DescribeToManifestTest(unittest.TestCase):
    def _llm_manifest_dict(self) -> dict:
        raw = copy.deepcopy(templates.TEMPLATES[0])
        raw["id"] = "llm-built"
        raw["name"] = "LLM生成模块"
        return raw

    def test_describe_no_llm_template(self):
        m = nl.describe_to_manifest("帮我管论文投稿")
        self.assertEqual(m["id"], "paper-manager")
        validate_manifest(m)

    def test_describe_no_llm_generic(self):
        m = nl.describe_to_manifest("绿植浇水 光照 施肥 修剪")
        self.assertIn("schema", m)
        validate_manifest(m)

    def test_llm_valid_json(self):
        payload = json.dumps(self._llm_manifest_dict(), ensure_ascii=False)
        calls: list[str] = []

        def llm(prompt: str) -> str:
            calls.append(prompt)
            return payload

        m = nl.describe_to_manifest("随便描述一下", llm=llm)
        self.assertEqual(m["id"], "llm-built")
        self.assertTrue(calls)
        validate_manifest(m)

    def test_llm_fenced_json(self):
        raw = self._llm_manifest_dict()
        payload = "```json\n" + json.dumps(raw, ensure_ascii=False) + "\n```"
        m = nl.describe_to_manifest("x", llm=lambda p: payload)
        self.assertEqual(m["id"], "llm-built")

    def test_llm_bad_json_falls_back(self):
        m = nl.describe_to_manifest("论文投稿", llm=lambda p: "{oops not json")
        # 降级到本地模板，仍是合法 manifest，绝不抛异常
        self.assertEqual(m["id"], "paper-manager")
        validate_manifest(m)

    def test_llm_raises_falls_back(self):
        def boom(prompt: str) -> str:
            raise RuntimeError("network down")

        m = nl.describe_to_manifest("论文投稿", llm=boom)
        self.assertEqual(m["id"], "paper-manager")
        validate_manifest(m)

    def test_llm_valid_json_but_invalid_schema_falls_back(self):
        bad = self._llm_manifest_dict()
        bad["id"] = "Bad ID!"  # 非法 id，校验必失败
        m = nl.describe_to_manifest("论文投稿",
                                    llm=lambda p: json.dumps(bad, ensure_ascii=False))
        self.assertEqual(m["id"], "paper-manager")

    def test_parse_fenced_text(self):
        raw = self._llm_manifest_dict()
        text = "这里是说明\n```json\n" + json.dumps(raw, ensure_ascii=False) + "\n```"
        m = nl.manifest_from_llm_text(text)
        self.assertIsNotNone(m)
        self.assertEqual(m["id"], "llm-built")

    def test_parse_bad_text_returns_none(self):
        self.assertIsNone(nl.manifest_from_llm_text("not json at all"))
        self.assertIsNone(nl.manifest_from_llm_text(None))
        self.assertIsNone(nl.manifest_from_llm_text(""))


class ReviseManifestTest(unittest.TestCase):
    def _base(self) -> dict:
        return templates.match_template("论文投稿")

    def test_revise_add_field_long_text(self):
        base = self._base()
        out = nl.revise_manifest(base, "加一个字段：备注（长文本）")
        labels = [f["label"] for f in out["schema"]["fields"]]
        self.assertIn("备注", labels)
        new_field = next(f for f in out["schema"]["fields"] if f["label"] == "备注")
        self.assertEqual(new_field["type"], "long_text")
        # layout 的 form / list 必须跟着补上该字段，否则前端渲染不出来
        for comp in out["layout"]["components"]:
            if comp["type"] in ("form", "list"):
                self.assertIn(new_field["key"], comp["fields"])
        self.assertEqual(out["version"], "0.1.1")
        # 原对象未被原地修改
        self.assertEqual(len(base["schema"]["fields"]), 4)

    def test_revise_add_enum_field(self):
        base = self._base()
        out = nl.revise_manifest(base, "加一个字段：优先级（单选高,中,低）")
        f = next(x for x in out["schema"]["fields"] if x["label"] == "优先级")
        self.assertEqual(f["type"], "enum")
        self.assertEqual(f["options"], ["高", "中", "低"])
        validate_manifest(out)

    def test_revise_add_field_fullwidth_comma_long_text(self):
        base = self._base()
        out = nl.revise_manifest(base, "加一个字段：笔记，长文本")
        new_field = next(f for f in out["schema"]["fields"] if f["label"] == "笔记")
        self.assertEqual(new_field["key"], "note")
        self.assertEqual(new_field["type"], "long_text")
        # layout 的 form 与 list 都必须带上新字段（前端渲染输入框 / 列表列）
        for comp in out["layout"]["components"]:
            if comp["type"] in ("form", "list"):
                self.assertIn("note", comp["fields"])
        validate_manifest(out)

    def test_revise_add_field_label_maps_to_tag_key(self):
        base = self._base()
        out = nl.revise_manifest(base, "加一个字段：标签")
        new_field = next(f for f in out["schema"]["fields"] if f["label"] == "标签")
        self.assertEqual(new_field["key"], "tag")
        for comp in out["layout"]["components"]:
            if comp["type"] in ("form", "list"):
                self.assertIn("tag", comp["fields"])
        validate_manifest(out)

    def test_revise_delete_field(self):
        base = self._base()
        out = nl.revise_manifest(base, "删掉字段 venue")
        keys = [f["key"] for f in out["schema"]["fields"]]
        self.assertNotIn("venue", keys)
        for comp in out["layout"]["components"]:
            if comp["type"] in ("form", "list"):
                self.assertNotIn("venue", comp["fields"])
        self.assertEqual(out["version"], "0.1.1")
        validate_manifest(out)

    def test_revise_set_required(self):
        base = self._base()
        out = nl.revise_manifest(base, "把 venue 改成必填")
        f = next(x for x in out["schema"]["fields"] if x["key"] == "venue")
        self.assertTrue(f["required"])

    def test_revise_rename_field(self):
        base = self._base()
        out = nl.revise_manifest(base, "把 title 改名为论文标题")
        f = next(x for x in out["schema"]["fields"] if x["key"] == "title")
        self.assertEqual(f["label"], "论文标题")

    def test_revise_unrecognized_returns_copy(self):
        base = self._base()
        out = nl.revise_manifest(base, "帮我分析一下最近的心情和天气")
        self.assertEqual(out, base)
        self.assertEqual(out["version"], base["version"])
        self.assertIsNot(out, base)

    def test_revise_llm_failure_still_applies_local_rule(self):
        base = self._base()
        out = nl.revise_manifest(base, "加一个字段：备注（长文本）",
                                 llm=lambda p: "broken json")
        self.assertIn("备注", [f["label"] for f in out["schema"]["fields"]])
        validate_manifest(out)

    def test_revise_llm_raises_returns_original(self):
        base = self._base()

        def boom(prompt: str) -> str:
            raise RuntimeError("x")

        out = nl.revise_manifest(base, "随便聊聊", llm=boom)
        self.assertEqual(out, base)

    def test_bump_version(self):
        self.assertEqual(nl.bump_version("0.1.0"), "0.1.1")
        self.assertEqual(nl.bump_version("1.2.3"), "1.2.4")
        self.assertEqual(nl.bump_version("bad"), "0.1.0")
        self.assertEqual(nl.bump_version(None), "0.1.0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
