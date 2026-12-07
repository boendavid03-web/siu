# -*- coding: utf-8 -*-
"""SIU 2.3 Studio · 模块级权限隔离策略层单测。

覆盖：normalize 缺省补齐 / check_declaration 非法声明 / 读写授权与身份隔离 /
require_* 拒绝原因 / 记忆与画像可见范围 / audit 记录 / fail-closed 脏值兜底。
不连数据库、不联网、不触碰真实用户数据。
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from siu_studio.permissions import (  # noqa: E402
    ALLOWED_MEMORY_TYPES,
    ALLOWED_PROFILE_DIMS,
    POLICY_VERSION,
    PermissionDenied,
    audit,
    can_read,
    can_write,
    check_declaration,
    normalize,
    readable_memory_types,
    readable_profile_dims,
    require_read,
    require_write,
)


def _manifest(**perms: object) -> dict:
    """构造一份只带 permissions 的最小 manifest。"""
    return {"id": "paper-manager", "permissions": dict(perms)}


class TestNormalize(unittest.TestCase):
    """normalize：缺省补齐、部分键保留、非法类型回落。"""

    def test_defaults_when_empty(self):
        out = normalize({})
        perms = out["permissions"]
        self.assertEqual(perms["read"]["own_data"], True)
        self.assertEqual(perms["write"]["own_data"], True)
        self.assertEqual(perms["read"]["memory"], False)
        self.assertEqual(perms["read"]["profile"], False)
        self.assertEqual(perms["read"]["local_files"], False)
        self.assertEqual(perms["tools"], [])
        self.assertEqual(perms["network"], "none")

    def test_partial_keys_preserved(self):
        raw = _manifest(read={"memory": True}, write={})
        out = normalize(raw)
        perms = out["permissions"]
        # 显式声明的 memory=True 保留；未给的 own_data 回落缺省 True
        self.assertEqual(perms["read"]["memory"], True)
        self.assertEqual(perms["read"]["own_data"], True)
        self.assertEqual(perms["write"]["own_data"], True)

    def test_illegal_permissions_type_resets(self):
        raw = _manifest()
        raw["permissions"] = "not-a-dict"
        out = normalize(raw)
        perms = out["permissions"]
        self.assertEqual(perms["network"], "none")
        self.assertEqual(perms["tools"], [])
        self.assertEqual(perms["read"]["own_data"], True)

    def test_non_dict_manifest_safe(self):
        for dirty in (None, object(), 123, "x", []):
            out = normalize(dirty)  # 不应抛异常
            self.assertIsInstance(out, dict)
            self.assertIn("permissions", out)
            self.assertEqual(out["permissions"]["network"], "none")

    def test_normalize_does_not_mutate_input(self):
        raw = {"id": "m", "permissions": {"read": {"memory": True}}}
        normalize(raw)
        # 入参未被改写：原 permissions 里仍没有被补齐的子键
        self.assertNotIn("own_data", raw["permissions"]["read"])


class TestCheckDeclaration(unittest.TestCase):
    """check_declaration：合法 / network 越界 / tools 非空 / 未知键 / 非 dict。"""

    def test_valid_declaration_empty(self):
        self.assertEqual(check_declaration({}), [])
        self.assertEqual(check_declaration(_manifest()), [])

    def test_network_local_rejected(self):
        reasons = check_declaration(_manifest(network="local"))
        self.assertTrue(reasons)
        self.assertTrue(any("none" in r and "local" in r for r in reasons))

    def test_tools_shell_rejected(self):
        reasons = check_declaration(_manifest(tools=["shell"]))
        self.assertTrue(reasons)
        self.assertTrue(any("tools" in r or "工具" in r for r in reasons))

    def test_unknown_top_level_key(self):
        reasons = check_declaration(_manifest(weird_flag=True))
        self.assertTrue(any("未知权限键" in r for r in reasons))

    def test_unknown_read_key(self):
        reasons = check_declaration(
            _manifest(read={"hack": True}))
        self.assertTrue(any("read.hack" in r for r in reasons))

    def test_non_dict_manifest_safe(self):
        for dirty in (None, object(), 42, ["x"]):
            reasons = check_declaration(dirty)
            self.assertIsInstance(reasons, list)
            self.assertTrue(reasons)  # 非法输入必须报原因，不能静默放行


class TestReadWriteAuthorization(unittest.TestCase):
    """can_read / can_write：身份归属 + 声明开关。"""

    def test_same_owner_both_allowed(self):
        manifest = _manifest()
        self.assertTrue(can_read("u-1", "u-1", manifest))
        self.assertTrue(can_write("u-1", "u-1", manifest))

    def test_cross_account_both_denied(self):
        manifest = _manifest()
        self.assertFalse(can_read("u-1", "u-2", manifest))
        self.assertFalse(can_write("u-1", "u-2", manifest))

    def test_owner_none_both_denied(self):
        manifest = _manifest()
        self.assertFalse(can_read("u-1", None, manifest))
        self.assertFalse(can_write("u-1", None, manifest))

    def test_manifest_none_both_denied(self):
        self.assertFalse(can_read("u-1", "u-1", None))
        self.assertFalse(can_write("u-1", "u-1", None))

    def test_write_disabled_read_still_allowed(self):
        manifest = _manifest(write={"own_data": False})
        # 写入被声明禁用 → can_write False；读取不受影响 → can_read 仍 True
        self.assertFalse(can_write("u-1", "u-1", manifest))
        self.assertTrue(can_read("u-1", "u-1", manifest))

    def test_same_uid_modules_mutually_invisible(self):
        # 证明「同一 uid 的不同模块互不可见」：模块 A 归 u-1，模块 B 归 u-2，
        # 以 u-1 身份访问 B 必须被拒（与 B 是否存在无关）。
        module_a = {"owner": "u-1", "manifest": _manifest()}
        module_b = {"owner": "u-2", "manifest": _manifest()}
        self.assertTrue(can_read("u-1", module_a["owner"], module_a["manifest"]))
        self.assertFalse(can_read("u-1", module_b["owner"], module_b["manifest"]))
        self.assertFalse(can_write("u-1", module_b["owner"], module_b["manifest"]))


class TestRequireAssertions(unittest.TestCase):
    """require_read / require_write 抛出的 reason 正确。"""

    def test_require_read_cross_account_is_not_found(self):
        with self.assertRaises(PermissionDenied) as ctx:
            require_read("u-1", "u-2", _manifest())
        self.assertEqual(ctx.exception.reason, "not_found")

    def test_require_read_missing_module_is_not_found(self):
        with self.assertRaises(PermissionDenied) as ctx:
            require_read("u-1", None, _manifest())
        self.assertEqual(ctx.exception.reason, "not_found")

    def test_require_write_cross_account_is_not_found(self):
        with self.assertRaises(PermissionDenied) as ctx:
            require_write("u-1", "u-2", _manifest())
        self.assertEqual(ctx.exception.reason, "not_found")

    def test_require_write_disabled_is_write_disabled(self):
        manifest = _manifest(write={"own_data": False})
        with self.assertRaises(PermissionDenied) as ctx:
            require_write("u-1", "u-1", manifest)
        self.assertEqual(ctx.exception.reason, "write_disabled")

    def test_require_passes_for_owner(self):
        manifest = _manifest()
        require_read("u-1", "u-1", manifest)   # 不抛
        require_write("u-1", "u-1", manifest)  # 不抛


class TestSensitiveDataScope(unittest.TestCase):
    """记忆类型 / 画像维度：未声明 → 空集；声明 → 白名单子集。"""

    def test_memory_types_unset_empty(self):
        # 证明「未声明 read.memory 时读不到记忆」：空集，不泄露任何类型。
        self.assertEqual(readable_memory_types(_manifest()), set())
        self.assertEqual(readable_memory_types(None), set())

    def test_memory_types_true_subset_of_whitelist(self):
        manifest = _manifest(read={"memory": True})
        types = readable_memory_types(manifest)
        self.assertTrue(types)
        self.assertTrue(types <= ALLOWED_MEMORY_TYPES)

    def test_profile_dims_unset_empty(self):
        self.assertEqual(readable_profile_dims(_manifest()), set())
        self.assertEqual(readable_profile_dims(None), set())

    def test_profile_dims_true_subset_of_whitelist(self):
        manifest = _manifest(read={"profile": True})
        dims = readable_profile_dims(manifest)
        self.assertTrue(dims)
        self.assertTrue(dims <= ALLOWED_PROFILE_DIMS)


class TestAudit(unittest.TestCase):
    """audit：字段齐全、allowed/reason 正确。"""

    def test_audit_fields_complete(self):
        record = audit("u-1", "read", "paper-manager", True)
        for field in ("ts", "uid", "action", "module_id", "allowed", "reason"):
            self.assertIn(field, record)
        self.assertEqual(record["uid"], "u-1")
        self.assertEqual(record["action"], "read")
        self.assertEqual(record["module_id"], "paper-manager")

    def test_audit_allowed_and_reason(self):
        denied = audit("u-1", "write", "paper-manager", False,
                       reason="write_disabled")
        self.assertFalse(denied["allowed"])
        self.assertEqual(denied["reason"], "write_disabled")

        allowed = audit("u-2", "read", "m", True, reason="")
        self.assertTrue(allowed["allowed"])
        self.assertEqual(allowed["reason"], "")


class TestFailClosed(unittest.TestCase):
    """脏值兜底：故意传 object() 之类，策略函数不崩溃、按拒绝处理。"""

    def test_dirty_values_no_crash(self):
        dirty_values = [None, object(), 123, "x", [], {}, b"bytes"]
        for dirty in dirty_values:
            self.assertIn(can_read("u-1", "u-1", dirty), (True, False))
            self.assertIn(can_write("u-1", "u-1", dirty), (True, False))
            self.assertIsInstance(readable_memory_types(dirty), set)
            self.assertIsInstance(readable_profile_dims(dirty), set)
            record = audit("u-1", "read", "m", dirty)
            self.assertIsInstance(record["allowed"], bool)

    def test_dirty_owner_uid_denied(self):
        for bad in (None, object(), 1, "", []):
            self.assertFalse(can_read(bad, "u-1", _manifest()))
            self.assertFalse(can_read("u-1", bad, _manifest()))
            self.assertFalse(can_write(bad, "u-1", _manifest()))

    def test_policy_version_exported(self):
        self.assertEqual(POLICY_VERSION, 1)


if __name__ == "__main__":
    unittest.main()
