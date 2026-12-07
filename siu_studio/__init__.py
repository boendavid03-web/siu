# -*- coding: utf-8 -*-
"""SIU 2.3 Studio 包入口：导出契约 §2.4 / §2.5 规定的符号。"""
from __future__ import annotations

from .manifest import (
    ALLOWED_ACTIONS,
    ALLOWED_BOARDS,
    ALLOWED_COMPONENTS,
    ALLOWED_FIELD_TYPES,
    ALLOWED_KINDS,
    ALLOWED_TRIGGERS,
    FORBIDDEN_KEYS,
    MANIFEST_VERSION,
    ManifestError,
    manifest_diff,
    validate_manifest,
    validate_record,
)
from .store import StudioStore

__version__ = "2.3.0"

__all__ = [
    "ManifestError",
    "validate_manifest",
    "validate_record",
    "manifest_diff",
    "StudioStore",
    "__version__",
    "MANIFEST_VERSION",
    "ALLOWED_FIELD_TYPES",
    "ALLOWED_COMPONENTS",
    "ALLOWED_KINDS",
    "ALLOWED_BOARDS",
    "ALLOWED_TRIGGERS",
    "ALLOWED_ACTIONS",
    "FORBIDDEN_KEYS",
]
