"""对 SIU对话原型.html 里的 <script> 块做真实语法检查（node --check）。

为什么不用 node --check 整个 HTML：HTML 不是 JS。
为什么需要它：单文件前端没有构建步骤，语法错误只会在运行时炸。

用法：python tools/js_syntax_check.py [html ...]
退出码：0 全部通过；1 有语法错误；2 环境缺少 node。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT_RE = re.compile(r"(?s)<script(?:\s[^>]*)?>(.*?)</script>")
MIN_LEN = 40


def check_html(path: Path, node: str) -> list[str]:
    errors = []
    html = path.read_text(encoding="utf-8", errors="replace")
    blocks = SCRIPT_RE.findall(html)
    idx = 0
    for code in blocks:
        if len(code.strip()) < MIN_LEN:
            continue
        idx += 1
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as fh:
            fh.write(code)
            tmp = fh.name
        try:
            res = subprocess.run([node, "--check", tmp], capture_output=True, text=True, encoding="utf-8", errors="replace")
            if res.returncode != 0:
                first = (res.stderr or "").strip().splitlines()[:3]
                errors.append("%s#block%d: %s" % (path.name, idx, " | ".join(first)))
        finally:
            Path(tmp).unlink(missing_ok=True)
    return errors


def check_js_file(path: Path, node: str) -> list[str]:
    """直接对一个 .js 文件做语法检查（不执行、只解析）。"""
    res = subprocess.run([node, "--check", str(path)],
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        first = (res.stderr or "").strip().splitlines()[:3]
        return ["%s: %s" % (path.name, " | ".join(first))]
    return []


def main(argv: list[str]) -> int:
    node = shutil.which("node")
    if not node:
        print("[js] node not found, skipped")
        return 2
    targets = [Path(a) for a in argv[1:]]
    if not targets:
        targets = [p for p in Path.cwd().glob("*.html")]
    all_errors = []
    for t in targets:
        if not t.exists():
            continue
        if t.suffix.lower() == ".js":
            all_errors += check_js_file(t, node)
        else:
            all_errors += check_html(t, node)
    if all_errors:
        for e in all_errors:
            print("[js] FAIL " + e)
        return 1
    print("[js] ok: %d file(s)" % len(targets))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
