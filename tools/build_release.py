#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/build_release.py — 生成 SIU-Windows.zip 发布包（仅使用 Python 标准库）。

设计要点
--------
1. 白名单入包：运行所需的根文件（*.py / *.pyw + 显式清单）与指定目录；
   用户数据 / 备份 / 构建产物 / 测试与开发工具一律排除。
2. 打包前自检：候选路径命中禁带文件名/目录片段，或路径与文本内容中出现本机
   绝对用户路径（``<盘符>:\\Users\\``、``/home/``），直接失败并列出命中项，
   不生成带病 zip。
3. zip 内顶层目录固定为 ``SIU-Windows/``；脚本与包内文件都不写死
   ``C:\\Users\\<用户名>``、``Desktop`` 之类绝对路径，解压到任意路径均可运行。
4. 输出 zip 落在仓库根目录：``SIU-Windows.zip``。

用法
----
    python tools/build_release.py            # 打包
    python tools/build_release.py --dry-run # 只打印清单与自检结果，不写 zip
"""

from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

# ---------------------------------------------------------------------------
# 路径与常量
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
ZIP_NAME = "SIU-Windows.zip"
TOP_DIR = "SIU-Windows"

# 目录片段整段命中即排除（小写比较）。
EXCLUDED_DIR_SEGMENTS_EXACT = {
    "node_modules", "android", "capacitor-www",
    "user_states", "user_memory", "studio_data", "alpha_demo",
    ".venv", "venv", ".git", ".github", "__pycache__", ".pytest_cache",
    "tests", "tools", "packaging", "_data_backups",
}

# 目录片段前缀/后缀规则（小写比较）。
EXCLUDED_DIR_PREFIXES = ("backup_", "user_")
EXCLUDED_DIR_SUFFIXES = ("_backups",)

# 禁带文件名（整名精确匹配，小写比较）。
EXCLUDED_FILE_NAMES = {
    "siu_state.json", "siu_auth.json", "siu_invites.json", "settings.json", "CONTRACT.md",
    "pushes_queue.json", "siu_persona.json", "siu_rain.json",
    "siu_file_access.json", "siu_organize.json", "siu_organize_last.json",
    "siu_organize_seen.json", "siu_push_seen.json", "siu_tray.alive",
}

# 禁带文件名后缀 / 通配片段。
EXCLUDED_FILE_SUFFIXES = (".log", ".pyc", ".pyo", ".tmp", ".bak", ".jsonl")
EXCLUDED_FILE_GLOBS = ("siu_state_*.json",)

# 根目录显式入包文件（根目录 *.py / *.pyw 由通配规则自动入包）。
ROOT_INCLUDE_EXPLICIT = {
    "SIU对话原型.html", "sw.js", "manifest.webmanifest", "personas.json",
    "studio_ui.js", "README.md", "README-快速开始.txt", "requirements.txt",
    "启动SIU对话.bat", "启动SIU后台.vbs", "启动SIU桌面版.vbs", "演示模式.bat",
    "安装桌面壳.bat",
    "SIU桌面版.pyw", "LICENSE", "siu_icon_u.ico",
}

# 整目录入包（相对仓库根）。docs/ 只挑面向使用者的说明，内部设计/验收文档不进包，
# 它们既含本机绝对路径，也不该出现在公开下载里。
INCLUDE_DIRS = [
    "icons", "siu_memory", "siu_context", "siu_understanding", "siu_studio",
    "studio_ui", "siu_agent", "avatars", "runtime",
]

# docs/ 下单独入包的面向使用者文档。
INCLUDE_DOC_FILES = ["docs/DEMO_MODE.md"]

# 必须以 CRLF 行尾入包的脚本（cmd.exe 解析 LF-only 的 .bat 会把 for/if 块截断，
# 表现为“未找到 python”“'do' 不是内部或外部命令”这类假故障）。
# .vbs 是 UTF-16LE，由 .gitattributes 标成 binary 防止行尾转换，这里不再改动。
CRLF_SUFFIXES = {".bat", ".cmd"}

# tools/ 默认整体排除（开发脚本不进包），但启动器 .bat 直接调用的运行时脚本必须入包，
# 否则“解压即用”会假报“端口都被占用 / 健康检查超时”。
ALLOWED_TOOL_FILES = {
    "tools/siu_port_probe.py",
    "tools/siu_wait_health.py",
}

# 做内容绝对路径扫描的文本类扩展名。
TEXT_SCAN_SUFFIXES = {
    ".py", ".pyw", ".js", ".html", ".htm", ".md", ".txt", ".json",
    ".webmanifest", ".css", ".ps1", ".vbs", ".bat", ".xml", ".ini",
}

# 本机绝对用户路径：Windows 盘符:\Users\ 或 POSIX /home/。
ABS_USER_PATH_RE = re.compile(r"[A-Za-z]:[\\/]Users[\\/]|/home/")

# 根目录必须存在的运行时文件（缺失则打包失败）。
REQUIRED_ROOT_FILES = [
    "siu_deepseek_proxy.py", "SIU对话原型.html", "SIU桌面版.pyw",
    "sw.js", "manifest.webmanifest", "personas.json", "studio_ui.js",
    "启动SIU对话.bat", "启动SIU桌面版.vbs", "演示模式.bat",
    "README.md", "README-快速开始.txt", "requirements.txt",
]


# ---------------------------------------------------------------------------
# 规则判定
# ---------------------------------------------------------------------------

def _segments(rel_posix: str) -> list[str]:
    return [s.lower() for s in rel_posix.split("/") if s]


def is_excluded_dir_segment(seg: str) -> bool:
    if seg in EXCLUDED_DIR_SEGMENTS_EXACT:
        return True
    if any(seg.startswith(p) for p in EXCLUDED_DIR_PREFIXES):
        return True
    if any(seg.endswith(s) for s in EXCLUDED_DIR_SUFFIXES):
        return True
    return False


def is_excluded_file(name: str) -> bool:
    low = name.lower()
    if low in EXCLUDED_FILE_NAMES:
        return True
    if any(low.endswith(suf) for suf in EXCLUDED_FILE_SUFFIXES):
        return True
    # siu_state_*.json 这类通配。
    if low.startswith("siu_state_") and low.endswith(".json"):
        return True
    return False


def classify(rel_posix: str) -> tuple[bool, str]:
    """返回 (是否排除, 原因)。rel_posix 为相对仓库根的 POSIX 路径。"""
    if rel_posix in ALLOWED_TOOL_FILES:
        return False, ""
    parts = _segments(rel_posix)
    dirs, name = parts[:-1], parts[-1]
    for seg in dirs:
        if is_excluded_dir_segment(seg):
            return True, f"目录片段排除: {seg}"
    if is_excluded_file(name):
        return True, f"禁带文件: {name}"
    return False, ""


def is_root_included_file(name: str) -> bool:
    low = name.lower()
    # 根目录 *.py / *.pyw 自动入包，但本机的历史备份（backup_*/…_before_*）不进包：
    # 它们含本机绝对路径与旧逻辑，既非运行必需，也会触发绝对路径自检。
    if low.startswith("backup") or "_before_" in low:
        return False
    if name in ROOT_INCLUDE_EXPLICIT:
        return True
    if name.endswith(".py") or name.endswith(".pyw"):
        return True
    return False


# ---------------------------------------------------------------------------
# 收集入包清单
# ---------------------------------------------------------------------------

def collect_included() -> list[Path]:
    included: list[Path] = []

    # 1) 根目录文件
    for entry in sorted(ROOT.iterdir()):
        if not entry.is_file():
            continue
        if is_root_included_file(entry.name):
            rel = entry.name
            excluded, _ = classify(rel)
            if not excluded:
                included.append(entry)

    # 2) 指定目录递归
    for dir_rel in INCLUDE_DIRS:
        base = ROOT / dir_rel
        if not base.exists():
            continue
        for entry in sorted(base.rglob("*")):
            if not entry.is_file():
                continue
            rel = entry.relative_to(ROOT).as_posix()
            excluded, _ = classify(rel)
            if not excluded:
                included.append(entry)

    # 3) 启动器运行时依赖（tools/ 下个别脚本）
    for rel in sorted(ALLOWED_TOOL_FILES):
        p = ROOT / rel
        if p.is_file():
            included.append(p)

    # 4) 面向使用者的单篇 docs（如演示模式说明）
    for rel in INCLUDE_DOC_FILES:
        p = ROOT / rel
        if p.is_file():
            included.append(p)

    return included


def collect_excluded_present() -> list[tuple[str, str]]:
    """扫描整棵源码树，列出命中排除规则的文件（供人工核对：这些都不得进 zip）。"""
    hits: list[tuple[str, str]] = []
    for entry in sorted(ROOT.rglob("*")):
        if not entry.is_file():
            continue
        rel = entry.relative_to(ROOT).as_posix()
        # .git 内部对象噪声不展开列示。
        if rel.startswith(".git/"):
            continue
        excluded, reason = classify(rel)
        if excluded:
            hits.append((rel, reason))
    return hits


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------

def scan_abs_paths(files: list[Path]) -> list[str]:
    """扫描候选文件的路径与文本内容，返回绝对用户路径命中清单。"""
    hits: list[str] = []
    for f in files:
        rel = f.relative_to(ROOT).as_posix()
        if ABS_USER_PATH_RE.search(rel):
            hits.append(f"[路径] {rel}: 命中绝对用户路径")
        if f.suffix.lower() in TEXT_SCAN_SUFFIXES:
            try:
                text = f.read_text(encoding="utf-8", errors="ignore")
            except OSError as exc:
                hits.append(f"[读取失败] {rel}: {exc}")
                continue
            for lineno, line in enumerate(text.splitlines(), start=1):
                if ABS_USER_PATH_RE.search(line):
                    hits.append(f"[内容] {rel}:{lineno}: {line.strip()[:120]}")
    return hits


def preflight(included: list[Path]) -> list[str]:
    problems: list[str] = []

    # 必需运行时文件必须齐全。
    for req in REQUIRED_ROOT_FILES:
        if not (ROOT / req).exists():
            problems.append(f"缺少必需运行时文件: {req}")

    # 入包路径不得命中排除规则（双保险）。
    for f in included:
        rel = f.relative_to(ROOT).as_posix()
        excluded, reason = classify(rel)
        if excluded:
            problems.append(f"入包文件命中排除规则: {rel}（{reason}）")

    # 绝对用户路径扫描（路径 + 文本内容）。
    problems.extend(scan_abs_paths(included))
    problems.extend(check_launcher_deps(included))
    return problems


# 启动器里引用的本地脚本：python "tools\xxx.py" -> tools/xxx.py
LAUNCHER_REF_RE = re.compile(r"[\\/\"']((?:[\w\-.]+[\\/])+[\w\-.]+\.py)")


def check_launcher_deps(included: list[Path]) -> list[str]:
    """启动器 .bat 调用的本地脚本必须在包内，否则“解压即用”必然失败。"""
    present = {f.relative_to(ROOT).as_posix() for f in included}
    problems: list[str] = []
    for f in included:
        if f.suffix.lower() not in {".bat", ".cmd"}:
            continue
        text = f.read_text(encoding="utf-8", errors="ignore")
        for ref in LAUNCHER_REF_RE.findall(text):
            rel = ref.replace("\\", "/").lstrip("./")
            if rel not in present:
                problems.append(
                    f"启动器依赖缺失: {f.name} 调用 {rel}，但该文件未入包"
                )
    return problems


# ---------------------------------------------------------------------------
# 打包
# ---------------------------------------------------------------------------

def _normalize_crlf(raw: bytes) -> bytes:
    """把脚本行尾统一成 CRLF；保留原编码（UTF-16 BOM / UTF-8 / 其他按字节处理）。"""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
        fixed = text.replace("\r\n", "\n").replace("\n", "\r\n")
        return fixed.encode("utf-16")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
        fixed = text.replace("\r\n", "\n").replace("\n", "\r\n")
        return fixed.encode("latin-1")
    fixed = text.replace("\r\n", "\n").replace("\n", "\r\n")
    return fixed.encode("utf-8")


def _has_crlf(raw: bytes) -> bool:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16", errors="ignore")
    else:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
    return "\r\n" in text


def _write_entry(zf: zipfile.ZipFile, f: Path, arcname: str) -> bool:
    """写入一个条目；脚本类文件强制 CRLF，返回是否做过行尾规范化。"""
    if f.suffix.lower() in CRLF_SUFFIXES:
        raw = f.read_bytes()
        fixed = _normalize_crlf(raw)
        zf.writestr(arcname, fixed)
        return fixed != raw
    zf.write(f, arcname=arcname)
    return False


def build_zip(included: list[Path], zip_path: Path) -> list[str]:
    if zip_path.exists():
        zip_path.unlink()
    normalized: list[str] = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in included:
            rel = f.relative_to(ROOT).as_posix()
            arcname = f"{TOP_DIR}/{rel}"
            if _write_entry(zf, f, arcname):
                normalized.append(rel)
    return normalized


def main(argv: list[str]) -> int:
    dry_run = "--dry-run" in argv

    included = collect_included()
    excluded_present = collect_excluded_present()

    print("=== SIU 发布包打包自检 ===")
    print(f"仓库根   : {ROOT}")
    print(f"目标 zip : {ROOT / ZIP_NAME}")
    print(f"入包文件 : {len(included)} 个")
    print()

    problems = preflight(included)
    if problems:
        print("!! 自检未通过，已中止打包（未生成 zip）：")
        for p in problems:
            print("  - " + p)
        return 1

    print("--- 入包清单 ---")
    for f in included:
        print("  " + f.relative_to(ROOT).as_posix())
    print()

    print(f"--- 源码树中被排除的文件（{len(excluded_present)} 项，均不得进包）---")
    for rel, reason in excluded_present:
        print(f"  - {rel}  ({reason})")
    print()

    if dry_run:
        print("DryRun：未写入 zip。")
        return 0

    zip_path = ROOT / ZIP_NAME
    normalized = build_zip(included, zip_path)
    for rel in normalized:
        print(f"（已把行尾规范为 CRLF 入包：{rel}）")
    print()

    # 复核 zip 清单：禁带项不得出现；脚本类文件必须是 CRLF。
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        leaked: list[str] = []
        for name in names:
            rel = name[len(TOP_DIR) + 1:] if name.startswith(TOP_DIR + "/") else name
            excluded, reason = classify(rel)
            if excluded:
                leaked.append(f"{name}（{reason}）")
        if leaked:
            print("!! zip 内发现禁带项，打包失败：")
            for item in leaked:
                print("  - " + item)
            zip_path.unlink(missing_ok=True)
            return 1
        bad_eol = [
            name for name in names
            if name.lower().endswith(tuple(CRLF_SUFFIXES))
            and not _has_crlf(zf.read(name))
        ]
        if bad_eol:
            print("!! zip 内脚本文件行尾不是 CRLF（cmd.exe 会误解析），打包失败：")
            for item in bad_eol:
                print("  - " + item)
            zip_path.unlink(missing_ok=True)
            return 1

    size = zip_path.stat().st_size
    print("=== 打包完成 ===")
    print(f"zip 路径 : {zip_path}")
    print(f"字节大小 : {size}")
    print(f"文件数   : {len(names)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

