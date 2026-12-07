# -*- coding: utf-8 -*-
"""SIU 2.3 Studio · 自然语言层薄转发入口。

实现已按冻结契约拆分到：
- :mod:`siu_studio.generator` —— 自然语言 → manifest 生成（含一次校验重试）；
- :mod:`siu_studio.editor`   —— manifest 修改（本地规则 / LLM 降级 / 版本递增）。

本文件只做符号 re-export，**不再包含实现逻辑**；routes 与既有测试仍从
``siu_studio.nl`` 取 ``describe_to_manifest`` / ``revise_manifest`` /
``manifest_from_llm_text`` 等符号。
"""
from __future__ import annotations

from siu_studio.generator import (
    describe_to_manifest,
    manifest_from_llm_text,
)
from siu_studio.editor import (
    bump_version,
    compute_diff,
    revise_manifest,
)

__all__ = [
    "describe_to_manifest",
    "revise_manifest",
    "manifest_from_llm_text",
    "bump_version",
    "compute_diff",
]
