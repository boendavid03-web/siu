# -*- coding: utf-8 -*-
"""
独立 QA —— Capacitor 安卓壳（被测 B）工程与产物验收脚本。

只读：解析 package.json / capacitor.config.ts / build.gradle / Manifest / assets 配置；
搜索 APK/AAB；核对环境变量与缺失工具链。不执行 cap sync / gradle（避免改动 android/ 与
触发下载工具链）。工程生成成功 ≠ APK 已产出；无 APK 一律 BLOCKED，不伪造。

用法：
  python.exe tests/acceptance_android_shell.py
"""
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from datetime import datetime

BASE = Path(__file__).resolve().parent.parent
EVD = BASE / "tests" / "qa_evidence_pwa"
EVD.mkdir(parents=True, exist_ok=True)

RESULTS = []


def record(case, expect, actual, evidence, verdict):
    RESULTS.append({"case": case, "expect": expect, "actual": actual,
                    "evidence": evidence, "verdict": verdict})
    print(f"[{verdict}] {case} | expect={expect} | actual={actual}", flush=True)


def read_text(p):
    try:
        return Path(p).read_text(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return None


def run_cmd(args, timeout=20):
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout,
                           text=True, encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:  # noqa: BLE001
        return None, repr(e)


def main():
    # ---- 工程结构 ----
    android = BASE / "android"
    required_files = [
        "app/src/main/AndroidManifest.xml",
        "app/build.gradle",
        "app/src/main/assets/capacitor.config.json",
        "gradlew.bat",
        "settings.gradle",
        "build.gradle",
    ]
    missing = [f for f in required_files if not (android / f).exists()]
    record("B1-project", "android/ 工程脚手架齐全（Manifest/gradle/wrapper/assets 配置）",
           f"missing={missing}", "", "PASS" if not missing else "FAIL")

    # ---- capacitor.config.ts 字段 ----
    cfg_ts = read_text(BASE / "capacitor.config.ts") or ""
    app_id_ts = re.search(r"appId:\s*'([^']+)'", cfg_ts)
    app_name_ts = re.search(r"appName:\s*'([^']+)'", cfg_ts)
    url_ts = re.search(r"url:\s*'([^']+)'", cfg_ts)
    ts_vals = {
        "appId": app_id_ts.group(1) if app_id_ts else None,
        "appName": app_name_ts.group(1) if app_name_ts else None,
        "server.url": url_ts.group(1) if url_ts else None,
    }
    ts_ok = (ts_vals["appId"] == "com.siu.app" and ts_vals["appName"] == "SIU"
             and ts_vals["server.url"] == "https://node.tail4e48f0.ts.net")
    record("B1-config-ts", "capacitor.config.ts: appId=com.siu.app / appName=SIU / server.url=Tailscale HTTPS",
           json.dumps(ts_vals, ensure_ascii=False), "", "PASS" if ts_ok else "FAIL")

    # ---- assets 内同步后的 capacitor.config.json ----
    cfg_json = read_text(android / "app/src/main/assets/capacitor.config.json")
    try:
        cfgj = json.loads(cfg_json)
    except Exception:  # noqa: BLE001
        cfgj = None
    j_vals = {
        "appId": (cfgj or {}).get("appId"),
        "appName": (cfgj or {}).get("appName"),
        "server.url": ((cfgj or {}).get("server") or {}).get("url"),
        "cleartext": ((cfgj or {}).get("server") or {}).get("cleartext"),
    }
    j_ok = (j_vals["appId"] == "com.siu.app" and j_vals["appName"] == "SIU"
            and j_vals["server.url"] == "https://node.tail4e48f0.ts.net"
            and j_vals["cleartext"] is False)
    record("B1-config-assets", "同步到 assets 的 capacitor.config.json 与 TS 一致、cleartext=false",
           json.dumps(j_vals, ensure_ascii=False), "", "PASS" if j_ok else "FAIL")

    # ---- build.gradle applicationId / namespace ----
    gradle = read_text(android / "app/build.gradle") or ""
    aid = re.search(r'applicationId\s+"([^"]+)"', gradle)
    ns = re.search(r'namespace\s+"([^"]+)"', gradle)
    gradle_vals = {"applicationId": aid.group(1) if aid else None,
                   "namespace": ns.group(1) if ns else None}
    g_ok = gradle_vals["applicationId"] == "com.siu.app" and gradle_vals["namespace"] == "com.siu.app"
    record("B1-gradle-id", "build.gradle applicationId/namespace = com.siu.app",
           json.dumps(gradle_vals, ensure_ascii=False), "", "PASS" if g_ok else "FAIL")

    # ---- package.json 依赖版本对齐 ----
    pkg = read_text(BASE / "package.json")
    try:
        pkgj = json.loads(pkg)
    except Exception:  # noqa: BLE001
        pkgj = {}
    deps = {**pkgj.get("dependencies", {}), **pkgj.get("devDependencies", {})}
    cap_versions = {k: v for k, v in deps.items() if k.startswith("@capacitor")}
    versions = set(cap_versions.values())
    record("B1-deps", "@capacitor/cli/core/android 版本对齐",
           json.dumps(cap_versions, ensure_ascii=False), "",
           "PASS" if len(versions) == 1 else "FAIL")

    # ---- sync 记录（引用 B 既有日志，不重复执行 cap sync）----
    sync_log = read_text(BASE / "tests/android_cap_sync.log") or ""
    sync_ok = "Sync finished" in sync_log or "copy android" in sync_log
    record("B1-sync-record", "npx cap sync 成功记录存在（日志证据）",
           f"sync_ok={sync_ok}", sync_log[:200], "PASS" if sync_ok else "BLOCKED")

    # ---- APK / AAB 是否真实存在 ----
    apks = list(android.rglob("*.apk")) + list(android.rglob("*.aab"))
    apk_rows = []
    for f in apks:
        size = f.stat().st_size
        can_unzip = False
        manifest_in = False
        try:
            with zipfile.ZipFile(f) as z:
                names = z.namelist()
                can_unzip = True
                manifest_in = "AndroidManifest.xml" in names
        except Exception:  # noqa: BLE001
            can_unzip = False
        apk_rows.append({"path": str(f), "bytes": size, "zip_ok": can_unzip,
                         "manifest_in_zip": manifest_in})
    (EVD / "b1_apk_search.json").write_text(json.dumps(apk_rows, ensure_ascii=False, indent=2), encoding="utf-8")

    # 环境缺失核验
    code_java, out_java = run_cmd(["powershell", "-NoProfile", "-Command",
                                  "try { java -version 2>&1 } catch { 'no java' }; "
                                  "if ($env:JAVA_HOME) { \"JAVA_HOME=$env:JAVA_HOME\" } else { 'JAVA_HOME=unset' }; "
                                  "if ($env:ANDROID_HOME) { \"ANDROID_HOME=$env:ANDROID_HOME\" } else { 'ANDROID_HOME=unset' }"])
    (EVD / "b1_env.txt").write_text(out_java, encoding="utf-8")
    gradle_log = read_text(BASE / "tests/android_gradle_build.log") or ""

    if apk_rows:
        real = all(r["bytes"] > 0 and r["zip_ok"] for r in apk_rows)
        record("B2-apk", "APK/AAB 真实存在且可解压出 AndroidManifest.xml",
               json.dumps(apk_rows, ensure_ascii=False), "", "PASS" if real else "FAIL")
    else:
        record("B2-apk", "APK/AAB 真实存在（路径/字节数/可解压 Manifest）",
               "未找到任何 .apk/.aab；android/app/build 下仅 .npmkeep",
               f"env={out_java.strip()} gradle_log={gradle_log.strip()}", "BLOCKED")

    # ---- 真机可安装性（项 9）----
    record("B3-real-device", "已在真机安装到主屏幕 / 可 adb install",
           "无真机、无 APK；PWA 可安装条件 ≠ 真机已安装", "", "BLOCKED")

    summary = {"ts": datetime.now().isoformat(), "results": RESULTS}
    (EVD / "android_shell_result.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    fails = [r for r in RESULTS if r["verdict"] == "FAIL"]
    blocked = [r for r in RESULTS if r["verdict"] == "BLOCKED"]
    print(f"\n===== 汇总: {len(RESULTS)} 项 | FAIL={len(fails)} BLOCKED={len(blocked)} =====", flush=True)
    for r in RESULTS:
        print(f"{r['case']}: {r['verdict']}", flush=True)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
