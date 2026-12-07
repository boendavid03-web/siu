# -*- coding: utf-8 -*-
"""SIU 2.3 Studio · manifest 兼容转发层。

校验器本体已搬到 :mod:`siu_studio.schema`；本模块保留老导入路径：
- ``from siu_studio.manifest import validate_manifest``
- ``from .manifest import ManifestError, manifest_diff, validate_manifest``
B 生成线（nl / templates）与集成线（routes）都在使用，符号与签名不变。
"""
from __future__ import annotations

from .schema import *  # noqa: F401,F403
from .schema import (  # noqa: F401  # 显式 re-export
    ALLOWED_ACTIONS,
    ALLOWED_BOARDS,
    ALLOWED_COMPONENTS,
    ALLOWED_FIELD_TYPES,
    ALLOWED_KINDS,
    ALLOWED_TRIGGERS,
    DEFAULT_ICON,
    FORBIDDEN_KEYS,
    MANIFEST_VERSION,
    MAX_ICON_LEN,
    MAX_MANIFEST_BYTES,
    ManifestError,
    manifest_diff,
    validate_manifest,
    validate_record,
)

__all__ = [
    "ManifestError",
    "validate_manifest",
    "validate_record",
    "manifest_diff",
    "MANIFEST_VERSION",
    "ALLOWED_FIELD_TYPES",
    "ALLOWED_COMPONENTS",
    "ALLOWED_KINDS",
    "ALLOWED_BOARDS",
    "ALLOWED_TRIGGERS",
    "ALLOWED_ACTIONS",
    "FORBIDDEN_KEYS",
    "DEFAULT_ICON",
    "MAX_ICON_LEN",
    "MAX_MANIFEST_BYTES",
]
