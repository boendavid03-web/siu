#!/usr/bin/env python3
"""SIU 只读邮件探针。

用途：
- 连接 163 / QQ / Gmail / 学校邮箱的 IMAP
- 只读最近邮件，不发送、不删除、不标记已读
- 简单打分，输出最值得处理的几封
- 先验证“能不能接、精选有没有用”，暂不接入 SIU 主界面

用法：
  python tools/mail_probe.py --check
  python tools/mail_probe.py --limit 20 --top 3
  python tools/mail_probe.py --account 163 --json
"""

from __future__ import annotations

import argparse
import base64
import json
import quopri
import re
import socket
import sys
from dataclasses import dataclass, asdict
from datetime import datetime
from email import message_from_bytes, policy
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
import imaplib


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG = BASE_DIR / "mail_accounts.local.json"


@dataclass
class MailItem:
    account: str
    uid: str
    date: str
    sender: str
    subject: str
    snippet: str
    score: int
    reasons: list[str]


def load_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise SystemExit(
            f"找不到配置文件：{path}\n"
            f"先复制 {path.with_name('mail_accounts.example.json')} 为 {path.name}，再填授权码。"
        )
    return json.loads(path.read_text(encoding="utf-8"))


def decode_text(value: Any) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(str(value))))
    except Exception:
        return str(value)


def decode_body(raw: bytes, cte: str) -> str:
    text = raw or b""
    cte = (cte or "").lower()
    try:
        if "base64" in cte:
            text = base64.b64decode(text, validate=False)
        elif "quoted-printable" in cte:
            text = quopri.decodestring(text)
    except Exception:
        pass
    try:
        decoded = text.decode("utf-8", errors="replace")
    except Exception:
        decoded = str(text)
    decoded = re.sub(r"<[^>]+>", " ", decoded)
    decoded = re.sub(r"\s+", " ", decoded).strip()
    return decoded


def header_value(msg, name: str) -> str:
    return decode_text(msg.get(name, ""))


def parse_date(value: str) -> datetime | None:
    try:
        return parsedate_to_datetime(value)
    except Exception:
        return None


def score_mail(sender: str, subject: str, snippet: str, vip: list[str]) -> tuple[int, list[str]]:
    text = f"{sender} {subject} {snippet}".lower()
    reasons: list[str] = []
    score = 0

    urgent_words = [
        "截止", "请确认", "请提交", "面试", "会议", "导师", "教务", "奖学金",
        "申请", "ddl", "deadline", "action required", "rsvp", "interview",
        "offer", "补交", "签字", "审核", "答辩",
    ]
    action_words = [
        "回复", "确认", "提交", "报名", "缴费", "选课", "填写", "上传",
        "参加", "参加", "预约", "领取", "核对",
    ]
    noise_words = ["广告", "促销", "优惠", "订阅", "newsletter", "unsubscribe", "推广"]

    for word in urgent_words:
        if word in text:
            score += 2
            reasons.append(f"含「{word}」")
            break
    for word in action_words:
        if word in text:
            score += 1
            reasons.append(f"需要「{word}」")
            break
    for word in noise_words:
        if word in text:
            score -= 2
            reasons.append("疑似广告/订阅")
            break

    if any(v and v.lower() in sender.lower() for v in vip):
        score += 3
        reasons.append("发件人在重点关注名单")

    if re.search(r"\b(?:20\d{2}[-/年])?\d{1,2}[-/月]\d{1,2}日?\b", text):
        score += 2
        reasons.append("含明确日期")
    if re.search(r"\b\d{1,2}:\d{2}\b", text):
        score += 1
        reasons.append("含具体时间")
    if "附件" in text or "attached" in text:
        score += 1
        reasons.append("提到附件")

    return score, reasons


def imap_connect(account: dict[str, Any]) -> imaplib.IMAP4_SSL:
    host = account["host"]
    port = int(account.get("port", 993))
    username = account["username"]
    password = account.get("password") or ""
    password_env = account.get("password_env")
    if password_env:
        import os
        password = os.getenv(password_env, password)
    if not password:
        raise RuntimeError(f"{account['name']}: 没有密码/授权码")

    conn = imaplib.IMAP4_SSL(host, port, timeout=25)
    conn.login(username, password)

    # 163 / QQ 要求客户端先发 ID，否则可能返回 Unsafe Login
    try:
        conn._simple_command("ID", '("name" "SIU" "version" "1.0" "vendor" "local")')
    except Exception:
        pass
    return conn


def fetch_account(account: dict[str, Any], limit: int) -> list[MailItem]:
    conn = imap_connect(account)
    try:
        mailbox = account.get("mailbox", "INBOX")
        typ, _ = conn.select(mailbox, readonly=True)
        if typ != "OK":
            raise RuntimeError(f"{account['name']}: 打不开 {mailbox}")

        typ, data = conn.search(None, "ALL")
        if typ != "OK":
            raise RuntimeError(f"{account['name']}: 搜索失败")
        ids = data[0].split()[-limit:]
        items: list[MailItem] = []
        vip = account.get("vip", [])

        for uid in ids:
            typ, parts = conn.fetch(
                uid,
                "(BODY.PEEK[HEADER] BODY.PEEK[TEXT]<0.1500> FLAGS)",
            )
            if typ != "OK":
                continue
            header_bytes = b""
            body_bytes = b""
            flags = ""
            for part in parts:
                if not isinstance(part, tuple):
                    continue
                meta, payload = part
                meta_u = meta.upper()
                if b"HEADER" in meta_u:
                    header_bytes += payload or b""
                elif b"TEXT" in meta_u:
                    body_bytes += payload or b""
                if b"FLAGS" in meta_u:
                    flags = meta.decode("utf-8", errors="replace")

            msg = message_from_bytes(header_bytes, policy=policy.default)
            subject = header_value(msg, "Subject") or "(无主题)"
            sender = header_value(msg, "From")
            date_raw = header_value(msg, "Date")
            cte = header_value(msg, "Content-Transfer-Encoding")
            snippet = decode_body(body_bytes, cte)
            score, reasons = score_mail(sender, subject, snippet, vip)

            items.append(
                MailItem(
                    account=account["name"],
                    uid=uid.decode("utf-8", errors="replace"),
                    date=date_raw,
                    sender=sender,
                    subject=subject,
                    snippet=snippet[:420],
                    score=score,
                    reasons=reasons,
                )
            )
        return items
    finally:
        try:
            conn.close()
        except Exception:
            pass
        try:
            conn.logout()
        except Exception:
            pass


def print_items(items: list[MailItem], top: int) -> None:
    ranked = sorted(items, key=lambda x: (-x.score, x.date))
    for i, item in enumerate(ranked[:top], 1):
        print(f"\n[{i}] score={item.score} | {item.account} | {item.date}")
        print(f"From: {item.sender}")
        print(f"Subject: {item.subject}")
        print(f"Why: {'; '.join(item.reasons) or '常规邮件'}")
        print(f"Snippet: {item.snippet[:300]}")
    print(f"\n共读取 {len(items)} 封，展示前 {min(top, len(items))} 封。")


def main() -> int:
    parser = argparse.ArgumentParser(description="SIU 只读邮件探针")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--account", help="只跑某个账号 name")
    parser.add_argument("--limit", type=int, default=20, help="每个账号读取最近 N 封")
    parser.add_argument("--top", type=int, default=3, help="输出前 N 封")
    parser.add_argument("--check", action="store_true", help="只测试登录，不拉邮件")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()

    config = load_config(args.config)
    accounts = [a for a in config.get("accounts", []) if a.get("enabled", True)]
    if args.account:
        accounts = [a for a in accounts if a.get("name") == args.account]
    if not accounts:
        print("没有启用的账号。检查 mail_accounts.local.json 的 enabled 字段。")
        return 2

    all_items: list[MailItem] = []
    failures: list[str] = []

    for account in accounts:
        name = account.get("name", account.get("username", "?"))
        try:
            if args.check:
                conn = imap_connect(account)
                conn.select(account.get("mailbox", "INBOX"), readonly=True)
                conn.logout()
                print(f"[OK] {name} 登录成功")
            else:
                items = fetch_account(account, max(1, args.limit))
                print(f"[OK] {name} 读取 {len(items)} 封", file=sys.stderr)
                all_items.extend(items)
        except Exception as exc:
            failures.append(f"{name}: {exc}")
            print(f"[FAIL] {name}: {exc}", file=sys.stderr)

    if args.check:
        return 0 if not failures else 1

    if args.json:
        print(json.dumps([asdict(x) for x in all_items], ensure_ascii=False, indent=2))
    else:
        print_items(all_items, max(1, args.top))

    if failures:
        print("\n失败账号：", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
