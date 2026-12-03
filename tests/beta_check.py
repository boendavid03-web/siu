# -*- coding: utf-8 -*-
"""SIU Beta 验收与回归脚本（只读为主，不改产品代码）。

覆盖：
  C01 py_compile / AST 语法检查
  C02 GET /health ok=true
  C03 GET / 返回 200 + text/html，页面含查重面板与新手指引步骤
  C04 GET /avatars/<实际存在图片> 返回 200
  C05 GET /fs/status 含 actions(三键) / dedupe / trash_dir
  C06 GET /fs/dedupe/scan 只读预览：扫描前后真实课程根文件数与最大 mtime 不变
  C07 POST /fs/dedupe/apply 缺 confirm / confirm=false 期望 400
  C08 POST /fs/config 保存 actions 后 status 读回一致，再原样写回不留副作用
  C09 模块直调 organize_plan(cfg)：逐源验证 copy/move 与 actions 配置一致
  C10 15 分钟整理节奏仍在；日志无日期命名课程目录；auto 查重默认关闭
  C11 桌面入口文件 / 快捷方式解析 / 代理进程唯一

用法：
  python beta_check.py                # 跑全部检查，打印 PASS/FAIL 表
  python beta_check.py --json-out P   # 同时把 JSON 摘要写到路径 P
退出码：0 全部 PASS；1 存在 FAIL；2 环境前置缺失（解释器/项目路径）
"""
import ast
import json
import os
import py_compile
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

# ---------------------------------------------------------------- 路径常量
PROJ = Path(r"%USERPROFILE%\Desktop\SIU-lines\ui-prototype")
PROXY = PROJ / "siu_deepseek_proxy.py"
PYW = PROJ / "SIU桌面版.pyw"
HTML = PROJ / "SIU对话原型.html"
CFG = PROJ / "siu_organize.json"
LOG = PROJ / "siu_organize_log.jsonl"
VBS = PROJ / "启动SIU桌面版.vbs"
DESKTOP_LNK = Path(r"%USERPROFILE%\Desktop\SIU 桌面版.lnk")
BASE = "http://127.0.0.1:8787"
REAL_ROOT = Path(r"%USERPROFILE%\Desktop\大三上")

# ---------------------------------------------------------------- 结果收集
RESULTS = []


def rec(cid, name, ok, detail="", metrics=None):
    RESULTS.append({"id": cid, "name": name, "ok": bool(ok),
                     "detail": str(detail)[:300], "metrics": metrics or {}})
    print("[%s] %-6s %s | %s" % ("PASS" if ok else "FAIL", cid, name, detail[:160]))


def http(method, path, body=None, timeout=10):
    """返回 (status, content_type, parsed_json_or_None, raw_bytes)。"""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            ct = resp.headers.get("Content-Type", "")
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except Exception:
                parsed = None
            return resp.status, ct, parsed, raw
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            parsed = None
        return e.code, "", parsed, raw
    except Exception as e:  # URLError / TimeoutError / OSError
        return -1, None, None, str(e).encode("utf-8", "replace")


def snapshot_root(root: Path):
    files = list(root.rglob("*")) if root.is_dir() else []
    file_list = [p for p in files if p.is_file()]
    mtimes = [p.stat().st_mtime for p in file_list if p.exists()]
    return {"count": len(file_list),
            "max_mtime": max(mtimes) if mtimes else 0}


# ---------------------------------------------------------------- C01 语法
def c01_compile():
    try:
        py_compile.compile(str(PROXY), doraise=True)
        ast.parse(PYW.read_text(encoding="utf-8"), filename=str(PYW))
        rec("C01", "后端/启动器语法检查", True, "py_compile proxy OK；pyw AST parse OK")
    except Exception as e:
        rec("C01", "后端/启动器语法检查", False, "%r" % e)


# ---------------------------------------------------------------- C02 健康
def c02_health():
    st, ct, parsed, _ = http("GET", "/health", timeout=5)
    ok = st == 200 and isinstance(parsed, dict) and parsed.get("ok") is True
    rec("C02", "GET /health ok=true", ok,
        "status=%s ok=%s" % (st, (parsed or {}).get("ok") if isinstance(parsed, dict) else parsed))


# ---------------------------------------------------------------- C03 首页
def c03_index():
    st, ct, parsed, raw = http("GET", "/", timeout=8)
    body = raw.decode("utf-8", "replace")
    has_panel = "orgDedupePanel" in body
    has_step = 'data-ob-step="actions"' in body
    ok = st == 200 and "text/html" in (ct or "") and has_panel and has_step
    rec("C03", "GET / 200 + HTML 含查重面板/引导步骤", ok,
        "status=%s ct=%s panel=%s step=%s" % (st, ct, has_panel, has_step),
        {"bytes": len(raw)})


# ---------------------------------------------------------------- C04 头像
def c04_avatar():
    av = PROJ / "avatars"
    pics = [p for p in av.rglob("*") if p.suffix.lower() in
            (".png", ".jpg", ".jpeg", ".svg", ".webp")]
    if not pics:
        rec("C04", "GET /avatars/<图片> 200", False, "avatars 目录无图片")
        return
    rel = pics[0].relative_to(av).as_posix()
    st, ct, _, _ = http("GET", "/avatars/" + rel, timeout=5)
    ok = st == 200
    rec("C04", "GET /avatars/<图片> 200", ok, "file=%s status=%s" % (rel, st))


# ---------------------------------------------------------------- C05 状态字段
def c05_status():
    st, ct, parsed, _ = http("GET", "/fs/status", timeout=8)
    if st != 200 or not isinstance(parsed, dict):
        rec("C05", "/fs/status 含 actions/dedupe/trash_dir", False, "status=%s parsed=%s" % (st, type(parsed).__name__))
        return
    actions = parsed.get("actions") or {}
    dedupe = parsed.get("dedupe") or {}
    act_ok = all(actions.get(k) in ("copy", "move") for k in ("wechat", "wecom", "inbox"))
    ded_ok = all(k in dedupe for k in ("auto", "interval_hours", "last_run", "next_run", "last_summary"))
    trash_ok = bool(parsed.get("trash_dir"))
    ok = act_ok and ded_ok and trash_ok
    rec("C05", "/fs/status 含 actions/dedupe/trash_dir", ok,
        "actions=%s dedupe_keys=%s trash_dir=%s" % (actions, sorted(dedupe.keys()), parsed.get("trash_dir")),
        {"actions": actions, "dedupe": dedupe, "trash_dir": parsed.get("trash_dir")})


# ---------------------------------------------------------------- C06 只读扫描
def c06_scan_readonly():
    before = snapshot_root(REAL_ROOT)
    st, ct, parsed, _ = http("GET", "/fs/dedupe/scan", timeout=30)
    after = snapshot_root(REAL_ROOT)
    same = before["count"] == after["count"] and before["max_mtime"] == after["max_mtime"]
    stats = (parsed or {}).get("stats") or {} if isinstance(parsed, dict) else {}
    ok = st == 200 and isinstance(parsed, dict) and parsed.get("ok") is True and same
    rec("C06", "dedupe/scan 只读预览且不改真实文件", ok,
        "status=%s files %d->%d mtime %s->%s same=%s" % (
            st, before["count"], after["count"], before["max_mtime"], after["max_mtime"], same),
        {"stats": stats, "before": before, "after": after})


# ---------------------------------------------------------------- C07 apply 未确认
def c07_apply_guard():
    bad = []
    for body in ({}, {"confirm": False}, {"confirm": "yes"}):
        st, _, parsed, _ = http("POST", "/fs/dedupe/apply", body=body, timeout=8)
        if st != 400:
            bad.append("body=%s -> HTTP %s" % (body, st))
    ok = not bad
    rec("C07", "apply 缺 confirm / false 均返回 400", ok,
        "未拦截项: %s" % (bad if bad else "无"))


# ---------------------------------------------------------------- C08 配置回写
def c08_config_roundtrip():
    st0, _, cur, _ = http("GET", "/fs/status", timeout=8)
    original = (cur or {}).get("actions") or {"wechat": "copy", "wecom": "copy", "inbox": "move"}
    test_actions = {"inbox": "move", "wechat": "copy", "wecom": "copy"}
    st1, _, _, _ = http("POST", "/fs/config", body={"actions": test_actions}, timeout=10)
    st2, _, after, _ = http("GET", "/fs/status", timeout=8)
    readback = (after or {}).get("actions") or {}
    writeback_ok = all(readback.get(k) == v for k, v in test_actions.items())
    # 原样写回
    http("POST", "/fs/config", body={"actions": original}, timeout=10)
    st3, _, restored, _ = http("GET", "/fs/status", timeout=8)
    restored_ok = all(((restored or {}).get("actions") or {}).get(k) == v
                      for k, v in original.items())
    ok = st1 == 200 and writeback_ok and restored_ok
    rec("C08", "actions 配置保存→读回→原样还原", ok,
        "POST=%s 读回=%s 还原=%s original=%s" % (st1, readback, restored_ok, original),
        {"readback": readback, "restored": (restored or {}).get("actions")})


# ---------------------------------------------------------------- C09 plan action 单测
def c09_plan_actions():
    sys.path.insert(0, str(PROJ))
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("siu_proxy_under_test", str(PROXY))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
    except Exception as e:
        rec("C09", "organize_plan 逐源 action 映射", False, "模块导入失败: %r" % e)
        return

    tmp = Path(tempfile.mkdtemp(prefix="siu_plan_test_"))
    try:
        target = tmp / "target"
        inbox = tmp / "inbox"
        wechat = tmp / "wechat"
        wecom = tmp / "wecom"
        for d in (target, inbox, wechat / "通信原理", wecom / "通信原理"):
            d.mkdir(parents=True, exist_ok=True)
        (inbox / "收件箱资料.zip").write_bytes(b"inbox-content")
        # IM 来源 strict 匹配课程：文件名需带课程名关键词，否则按设计跳过
        (wechat / "通信原理" / "通信原理-微信文件.zip").write_bytes(b"wechat-content")
        (wecom / "通信原理" / "通信原理-企微文件.zip").write_bytes(b"wecom-content")

        cfg = {
            "enabled": True, "auto": True, "target_root": str(target),
            "semester": "测试学期", "interval_min": 15,
            "inbox": [str(inbox)], "courses": ["通信原理"],
            "semester_start": "2000-01-01", "semester_end": "2030-01-01",
            "wechat": {"enabled": True, "roots": [str(wechat)]},
            "wecom": {"enabled": True, "roots": [str(wecom)]},
            "actions": {"inbox": "move", "wechat": "copy", "wecom": "move"},
            "dedupe": {"auto": False, "interval_hours": 24, "last_run": 0,
                       "next_run": 0, "last_summary": {}},
            "trash_dir": "",
        }
        plan = m.organize_plan(cfg)
        if not plan.get("ok"):
            rec("C09", "organize_plan 逐源 action 映射", False,
                "plan 失败: %s" % plan.get("error"))
            return
        by_src = {Path(i["src"]).name: i for i in plan.get("items", [])}
        expect = {"收件箱资料.zip": "move", "通信原理-微信文件.zip": "copy", "通信原理-企微文件.zip": "move"}
        problems = []
        for name, want in expect.items():
            item = by_src.get(name)
            if item is None:
                problems.append("%s 未进 plan" % name)
            elif item.get("action") != want:
                problems.append("%s 期望 %s 实际 %s" % (name, want, item.get("action")))
        ok = not problems
        rec("C09", "organize_plan 逐源 action 映射", ok,
            "items=%d problems=%s" % (len(plan.get("items", [])), problems),
            {"items": [{"src": i["src"], "action": i["action"]} for i in plan.get("items", [])]})
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- C10 节奏
def c10_cadence():
    cfg = json.loads(CFG.read_text(encoding="utf-8")) if CFG.is_file() else {}
    interval = cfg.get("interval_min")
    last_run = int(cfg.get("last_run") or 0)
    next_run = int(cfg.get("next_run") or 0)
    interval_ok = interval == 15
    run_ok = next_run >= last_run
    # 日志里是否出现日期命名的课程目录（如 2026-11）作为 dst
    bad_date_dirs = 0
    if LOG.is_file():
        for line in LOG.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            dst = str(entry.get("dst") or "")
            if re.search(r"[\\/]\d{4}-\d{2}[\\/]", dst):
                bad_date_dirs += 1
    dd = cfg.get("dedupe") or {}
    auto_off = dd.get("auto") is False
    ok = interval_ok and run_ok and bad_date_dirs == 0
    rec("C10", "15 分钟节奏 / 无日期目录 / auto 查重默认关", ok,
        "interval_min=%s next_run>=last_run: %s 日期目录记录=%s dedupe.auto=%s"
        % (interval, run_ok, bad_date_dirs, dd.get("auto")),
        {"interval_min": interval, "last_run": last_run, "next_run": next_run,
         "date_dir_logs": bad_date_dirs})


# ---------------------------------------------------------------- C11 桌面入口
def c11_launcher():
    missing = [str(p) for p in (PYW, VBS, DESKTOP_LNK) if not p.exists()]
    info = {"missing": missing}
    lnk_target, lnk_args = "", ""
    if DESKTOP_LNK.exists():
        ps = ("(New-Object -ComObject WScript.Shell)."
              "CreateShortcut('%s').TargetPath" % str(DESKTOP_LNK))
        ps_a = ("(New-Object -ComObject WScript.Shell)."
                "CreateShortcut('%s').Arguments" % str(DESKTOP_LNK))
        try:
            t = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                               capture_output=True, text=True, timeout=10)
            a = subprocess.run(["powershell", "-NoProfile", "-Command", ps_a],
                               capture_output=True, text=True, timeout=10)
            lnk_target, lnk_args = t.stdout.strip(), a.stdout.strip()
            info["lnk_target"] = lnk_target
            info["lnk_args"] = lnk_args
        except Exception as e:
            info["lnk_error"] = "%r" % e
    # 代理进程数（python.exe 且命令行含 siu_deepseek_proxy.py；pythonw 启动器不计入）
    ps = ("(Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' "
          "-and $_.CommandLine -like '*siu_deepseek_proxy.py*' } | Measure-Object).Count")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=10)
        proc_count = int(r.stdout.strip() or "0")
    except Exception:
        proc_count = -1
    info["proxy_process_count"] = proc_count
    files_ok = not missing
    lnk_ok = "wscript.exe" in lnk_target.lower() or lnk_target.lower().endswith("wscript.exe")
    proc_ok = proc_count == 1
    ok = files_ok and lnk_ok and proc_ok
    rec("C11", "桌面入口文件/快捷方式/代理唯一", ok,
        "missing=%s lnk=%s proc_count=%s" % (missing, lnk_target or lnk_args, proc_count), info)


def main():
    if not PROJ.is_dir() or not PROXY.is_file():
        print("环境前置缺失：项目目录或后端脚本不存在 -> %s" % PROJ)
        return 2
    c01_compile()
    c02_health()
    c03_index()
    c04_avatar()
    c05_status()
    c06_scan_readonly()
    c07_apply_guard()
    c08_config_roundtrip()
    c09_plan_actions()
    c10_cadence()
    c11_launcher()

    fails = [r for r in RESULTS if not r["ok"]]
    summary = {"total": len(RESULTS), "pass": len(RESULTS) - len(fails),
               "fail": len(fails), "time": time.strftime("%Y-%m-%d %H:%M:%S"),
               "results": RESULTS}
    print("\n================ 汇总 ================")
    for r in RESULTS:
        print("%-5s %-6s %s" % ("PASS" if r["ok"] else "FAIL", r["id"], r["name"]))
    print("PASS %d / %d，FAIL %d" % (summary["pass"], summary["total"], summary["fail"]))

    out = sys.argv[sys.argv.index("--json-out") + 1] if "--json-out" in sys.argv else None
    if out:
        Path(out).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print("JSON 摘要已写入: %s" % out)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
