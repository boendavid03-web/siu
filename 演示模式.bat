@echo off
chcp 65001 >nul
rem SIU 演示模式启动器：SIU_DEMO=1，本地假模型 + 合成演示数据，不需要 API Key。
rem 若当前后端版本尚未实现演示模式，本脚本仍会正常启动普通模式，不会报错退出。
cd /d "%~dp0"

set "SIU_DEMO=1"
rem 端口可用环境变量 SIU_PROXY_PORT 覆盖；未设置时默认 8787
if not defined SIU_PROXY_PORT set "SIU_PROXY_PORT=8787"
set "SIU_URL=http://127.0.0.1:%SIU_PROXY_PORT%/"

echo ============================================================
echo  [SIU] 演示模式：使用本地假模型与合成演示数据，不需要 API Key。
echo  演示数据写入独立演示目录，不读写你的真实状态；关闭本窗口即结束。
echo ============================================================
echo.

rem ---- 1) 端口已被占用：复用已在运行的实例，直接打开页面 ----
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort %SIU_PROXY_PORT% -State Listen -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }" >nul 2>nul
if not errorlevel 1 goto open

rem ---- 2) Python 自检：找不到或版本低于 3.10 时中文报错并暂停 ----
python -c "import sys" >nul 2>nul
if errorlevel 1 (
  echo [SIU] 未找到 python：请先安装 Python 3.10 或更高版本，安装时勾选 "Add Python to PATH"，然后重试。
  pause
  exit /b 1
)
python -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 10) else 1)"
if errorlevel 1 (
  echo [SIU] 需要 Python 3.10 或更高版本，当前 Python 版本过低，请升级后重试。
  python -c "import sys; print('当前版本：', sys.version.split()[0])"
  pause
  exit /b 1
)

rem ---- 3) 启动后端（SIU_DEMO=1 随进程环境传入；不支持时自动按普通模式运行）----
start "SIU 演示模式（保持本窗口打开）" /min cmd /c "set SIU_DEMO=1&& python siu_deepseek_proxy.py & echo. & echo [SIU] 演示后端已退出，详见上方报错 & pause"

rem ---- 4) 等待健康检查通过（最多约 20 秒）----
powershell -NoProfile -Command "$ok=$false; for($i=0;$i -lt 20;$i++){ try{ $r=Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:%SIU_PROXY_PORT%/health' -TimeoutSec 1; if($r.StatusCode -eq 200){$ok=$true;break} }catch{}; Start-Sleep -Milliseconds 1000 }; if(-not $ok){exit 1}"
if errorlevel 1 (
  echo [SIU] 后端健康检查超时，可能仍在启动；稍后手动访问 %SIU_URL%
)

:open
start "" "%SIU_URL%"
