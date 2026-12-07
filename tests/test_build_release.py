# -*- coding: utf-8 -*-
"""发布包契约：解压即用必须成立的三条硬约束。

1. 启动器 ``.bat`` 直接调用的本地脚本（端口探测 / 健康检查）必须入包，
   否则“解压后双击”会假报“端口都被占用 / 健康检查超时”。
2. 包内 Windows 脚本必须是 CRLF 行尾：cmd.exe 解析 LF-only 的 ``.bat``
   会把 for / if 块截断，表现为“未找到 python”“'do' 不是内部或外部命令”。
3. 用户数据文件（``settings.json`` 等）不得入包。

这些用例只读仓库文件、不写 zip、不出网。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.path.insert(0, str(ROOT / "tools"))
import build_release  # noqa: E402


class ReleasePackageContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.included = build_release.collect_included()
        self.rels = {f.relative_to(ROOT).as_posix() for f in self.included}

    def test_launcher_tool_scripts_are_included(self) -> None:
        for rel in ("tools/siu_port_probe.py", "tools/siu_wait_health.py"):
            self.assertIn(rel, self.rels, f"启动器依赖未入包: {rel}")

    def test_launcher_dependency_check_passes(self) -> None:
        problems = build_release.check_launcher_deps(self.included)
        self.assertEqual([], problems)

    def test_windows_scripts_keep_crlf(self) -> None:
        scripts = [f for f in self.included if f.suffix.lower() in {".bat", ".cmd", ".vbs"}]
        self.assertTrue(scripts, "发布包内应至少有一个 Windows 脚本")
        for f in scripts:
            fixed = build_release._normalize_crlf(f.read_bytes())
            self.assertTrue(build_release._has_crlf(fixed) or build_release._has_crlf(f.read_bytes()),
                            f"{f.name} 必须是 CRLF 行尾")
            self.assertTrue(build_release._has_crlf(fixed), f"{f.name} 规范化后仍无 CRLF")

    def test_vbs_encoding_survives_normalization(self) -> None:
        """UTF-16 的 .vbs 不能被字节级替换搞坏（BOM 与内容都要保住）。"""
        for f in self.included:
            if f.suffix.lower() != ".vbs":
                continue
            raw = f.read_bytes()
            fixed = build_release._normalize_crlf(raw)
            if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                self.assertTrue(fixed.startswith(raw[:2]), f"{f.name} BOM 丢失")
                self.assertIn("WScript", fixed.decode("utf-16"))

    def test_user_data_never_included(self) -> None:
        for name in ("settings.json", "siu_state.json", "siu_persona.json"):
            self.assertNotIn(name, self.rels)

    def test_required_root_files_present(self) -> None:
        self.assertEqual([], build_release.preflight(self.included))


if __name__ == "__main__":
    unittest.main()
