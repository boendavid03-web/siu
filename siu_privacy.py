# -*- coding: utf-8 -*-
"""SIU 出站内容隐私过滤（纯函数，无 IO、无全局状态）。

本机回环地址上的模型端点属于本地可信环境；远程端点（公网服务商）在发送前
必须剔除 sensitivity=="sensitive" 的记忆，并用占位符遮盖 prompt 里已知的
敏感正文。本模块不读盘、不发网络请求，可被单测直接 import。

被过滤的条目只记录条数 / ID 后缀，正文绝不进入日志或响应。
"""
from __future__ import annotations

import copy
import urllib.parse
from typing import Any

_PLACEHOLDER = "[已隐藏：敏感内容]"
_SENSITIVE_FLAG = "sensitive"
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def endpoint_is_local(base_url: str) -> bool:
    """解析 base_url 的 host，仅 127.0.0.1 / localhost / ::1 才算本机。

    解析失败、scheme 非 http(s)、host 为空 → 视为远程（保守，默认过滤）。
    """
    try:
        u = urllib.parse.urlsplit(str(base_url or "").strip())
        host = (u.hostname or "").lower().rstrip(".")
        if u.scheme not in ("http", "https") or not host:
            return False
        return host in _LOOPBACK_HOSTS
    except (ValueError, TypeError, AttributeError):
        return False


def filter_memories(items: list, *, local: bool) -> tuple[list, list]:
    """按目标端是否本机拆分记忆条目。

    返回 (kept, dropped_ids)：远程时剔除 sensitivity=="sensitive" 的条目，
    本机时全部保留。kept 为新列表，不就地修改原条目；dropped_ids 为被剔除
    条目的 memory_id / id（可能为空串）。
    """
    kept: list = []
    dropped_ids: list = []
    if local:
        return list(items or []), dropped_ids
    for it in (items or []):
        if isinstance(it, dict) and it.get("sensitivity") == _SENSITIVE_FLAG:
            dropped_ids.append(str(it.get("memory_id") or it.get("id") or ""))
        else:
            kept.append(it)
    return kept, dropped_ids


def scrub_sensitive(text: str, sensitive_texts: list[str] | None) -> tuple[str, int]:
    """把已知敏感记忆正文从任意文本里替换为占位符。

    返回 (scrubbed_text, hits)：hits 为发生替换的不同敏感正文条数
    （每条敏感正文在文本中出现多次也只计一次命中）。
    """
    hits = 0
    out = str(text or "")
    for s in sensitive_texts or []:
        needle = str(s or "").strip()
        if not needle:
            continue
        if needle in out:
            out = out.replace(needle, _PLACEHOLDER)
            hits += 1
    return out, hits


def _scrub_node(node: Any, texts: list[str], blocked: list, path: str) -> Any:
    """递归深拷贝并遮盖字符串值；命中的条目记入 blocked（id 为遍历路径）。"""
    if isinstance(node, dict):
        return {k: _scrub_node(v, texts, blocked, "%s/%s" % (path, k))
                for k, v in node.items()}
    if isinstance(node, list):
        return [_scrub_node(v, texts, blocked, "%s[%d]" % (path, i))
                for i, v in enumerate(node)]
    if isinstance(node, str):
        scrubbed, hits = scrub_sensitive(node, texts)
        if hits:
            blocked.append({"kind": "text", "id": path or "text",
                             "reason": "remote_scrub"})
        return scrubbed
    return node


def filter_context_for_model(payload: dict, *, base_url: str,
                             sensitive_texts: list[str] | None = None) -> dict:
    """返回 {"payload": 过滤后的副本, "blocked": [{"kind": "memory"|"text", "id": str, "reason": str}], "local": bool}
    规则：endpoint 非本机时 (1) 从 payload["memories"] 里剔除 sensitivity=="sensitive" 的条目，
    (2) 对 payload 里所有字符串值（深层遍历）做 scrub_sensitive，命中替换为 "[已隐藏：敏感内容]"，
    (3) blocked 里逐条记录原因（"remote_sensitive_memory" / "remote_scrub"）。
    原始 payload 不得被就地修改（深拷贝）。"""
    local = endpoint_is_local(base_url)
    if not isinstance(payload, dict):
        payload = {}
    clean: dict = copy.deepcopy(payload)
    blocked: list = []
    texts: list[str] = list(sensitive_texts or [])

    if not local:
        memories = clean.get("memories")
        if isinstance(memories, list):
            kept, dropped_ids = filter_memories(memories, local=False)
            clean["memories"] = kept
            for did in dropped_ids:
                blocked.append({"kind": "memory", "id": did,
                                "reason": "remote_sensitive_memory"})
        clean = _scrub_node(clean, texts, blocked, "")

    return {"payload": clean, "blocked": blocked, "local": local}
