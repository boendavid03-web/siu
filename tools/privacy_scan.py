"""公开仓库隐私扫描器。

两种用途：
1) 发布前检查（默认）：扫描 git 已跟踪文件 + 未跟踪但未被忽略的文件；
2) CI 守门（--strict）：有任何命中即 exit 1。

设计原则：宁可误报，不可漏报；但对明确的占位符（sk-xxxx、SIU-XXXX-XXXX）放行。

用法：
    python tools/privacy_scan.py                  # 扫描工作区
    python tools/privacy_scan.py --history        # 额外扫描 git 历史的 blob
    python tools/privacy_scan.py --strict --json  # CI 模式，输出 JSON
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# (标签, 正则, 严重度)
PATTERNS = [
    ("api-key-openai", re.compile(r"sk-[A-Za-z0-9_\-]{16,}"), "high"),
    ("api-key-github", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"), "high"),
    ("api-key-google", re.compile(r"AIza[0-9A-Za-z\-_]{30,}"), "high"),
    ("bearer-token", re.compile(r"Bearer\s+[A-Za-z0-9\-\._~\+/]{24,}"), "high"),
    ("private-key-block", re.compile(r"-----BEGIN (RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----"), "high"),
    ("windows-user-path", re.compile(r"[A-Za-z]:\\\\?Users\\\\?(?!<|%|USER|\$)[A-Za-z0-9_.\-]{2,}"), "medium"),
    ("invite-code", re.compile(r"SIU-[A-Z0-9]{4}-[A-Z0-9]{4}"), "medium"),
    ("personal-email", re.compile(r"[\w.+\-]+@(gmail|qq|163|126|foxmail|outlook|hotmail)\.com", re.I), "medium"),
    ("cn-mobile", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "low"),
]

# 明确允许的占位/示例
ALLOW_SUBSTRINGS = [
    "sk-xxxx",
    "sk-your",
    "sk-...",
    "SIU-XXXX-XXXX",
    "xxxx@example.com",
    "user@example.com",
    "C:\\Users\\<",
    "C:/Users/<",
    "%USERPROFILE%",
]

# 文件名级别的高危项：出现即命中（除非在 .example 模板里）
SENSITIVE_NAME_PATTERNS = [
    re.compile(r"^siu_state.*\.json$"),
    re.compile(r"^siu_auth\.json$"),
    re.compile(r"^siu_invites\.json$"),
    re.compile(r"^settings\.json$"),
    re.compile(r"\.db$"), re.compile(r"\.db-wal$"), re.compile(r"\.db-shm$"),
    re.compile(r"\.sqlite3?$"),
    re.compile(r"\.log$"),
    re.compile(r"^cookies?.*\.(json|txt)$"),
    re.compile(r"^.*邀请码.*\.txt$"),
    re.compile(r"^.*\.pem$"), re.compile(r"^.*\.p12$"),
]

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "archive"}
MAX_BYTES = 2 * 1024 * 1024


def _run(cmd, cwd):
    try:
        out = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace")
        return out.returncode, out.stdout
    except Exception:  # noqa: BLE001
        return 1, ""


def git_files(root: Path):
    code, out = _run(["git", "ls-files"], root)
    if code != 0:
        return []
    files = [root / line.strip() for line in out.splitlines() if line.strip()]
    # 同时覆盖未跟踪但未被忽略的文件（发布前最容易漏的就是这些）
    code2, out2 = _run(["git", "ls-files", "--others", "--exclude-standard"], root)
    if code2 == 0:
        files += [root / line.strip() for line in out2.splitlines() if line.strip()]
    return files


def walk_files(root: Path):
    result = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            result.append(Path(dirpath) / name)
    return result


def is_probably_binary(path: Path) -> bool:
    try:
        chunk = path.read_bytes()[:4096]
    except OSError:
        return True
    return b"\x00" in chunk


def scan_text(text: str, label: str):
    hits = []
    for tag, rx, sev in PATTERNS:
        for m in rx.finditer(text):
            snippet = m.group(0)
            if any(a.lower() in snippet.lower() for a in ALLOW_SUBSTRINGS):
                continue
            line_no = text.count("\n", 0, m.start()) + 1
            hits.append({"file": label, "line": line_no, "rule": tag, "severity": sev, "match": snippet[:80]})
    return hits


def scan_worktree(root: Path):
    hits = []
    files = git_files(root) or walk_files(root)
    for path in files:
        rel = str(path.relative_to(root)).replace("\\", "/") if str(path).startswith(str(root)) else str(path)
        name = path.name
        is_template = ".example" in rel or ".sample" in rel
        if not is_template:
            for rx in SENSITIVE_NAME_PATTERNS:
                if rx.search(name):
                    hits.append({"file": rel, "line": 0, "rule": "sensitive-filename", "severity": "high", "match": name})
                    break
        else:
            # 模板文件仍要挡住真正的高危密钥
            try:
                if path.stat().st_size <= MAX_BYTES and not is_probably_binary(path):
                    text = path.read_text(encoding="utf-8", errors="replace")
                    for tag, rx, sev in PATTERNS[:5]:
                        if sev == "high" and rx.search(text):
                            hits.append({"file": rel, "line": 0, "rule": tag, "severity": sev, "match": "(template)"})
            except OSError:
                pass
            continue
        try:
            if path.stat().st_size > MAX_BYTES or is_probably_binary(path):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        hits.extend(scan_text(text, rel))
    return hits


def scan_history(root: Path, limit_commits: int = 50):
    hits = []
    code, out = _run(["git", "rev-list", "--all", "--max-count=%d" % limit_commits], root)
    if code != 0:
        return hits
    revs = [r.strip() for r in out.splitlines() if r.strip()]
    for rev in revs:
        # git grep 在这个 rev 的树里找高危模式
        for tag, rx, sev in PATTERNS[:5]:
            code, out = _run(["git", "grep", "-I", "-n", "-E", rx.pattern, rev], root)
            if code == 0 and out.strip():
                for line in out.splitlines()[:5]:
                    hits.append({"file": "(history) " + rev[:8], "line": 0, "rule": tag, "severity": sev, "match": line[:120]})
    return hits


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--history", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    hits = scan_worktree(root)
    if args.history:
        hits += scan_history(root)

    if args.json:
        print(json.dumps({"root": str(root), "hits": hits, "count": len(hits)}, ensure_ascii=False, indent=2))
    else:
        if not hits:
            print("[privacy] clean: %d files scanned" % len(git_files(root) or walk_files(root)))
        else:
            print("[privacy] %d finding(s):" % len(hits))
            for h in hits[:80]:
                print("  [%s] %s:%s  %s  ->  %s" % (h["severity"], h["file"], h["line"], h["rule"], h["match"]))
            if len(hits) > 80:
                print("  ... and %d more" % (len(hits) - 80))

    if args.strict and hits:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
