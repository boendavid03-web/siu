@echo off
chcp 65001 >nul
rem SIU 对话启动器：端口探测 -> Python 3.10+ 自检 -> Key 探测 -> 起后端 -> 健康检查 -> 打开浏览器
cd /d "%~dp0"

rem 端口可用环境变量 SIU_PROXY_PORT 覆盖；未设置时默认 8787
if not defined SIU_PROXY_PORT set "SIU_PROXY_PORT=8787"
set "SIU_URL=http://127.0.0.1:%SIU_PROXY_PORT%/"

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

rem ---- 3) 探测 API Key：环境变量 DEEPSEEK_API_KEY/SIU_LLM_API_KEY -> settings.json；无 Key 自动演示模式 ----
set "SIU_DEMO="
python -c "import os,json,pathlib,sys; k=(os.environ.get('DEEPSEEK_API_KEY') or os.environ.get('SIU_LLM_API_KEY') or '').strip(); p=pathlib.Path('settings.json'); d=json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}; k=(k or str(d.get('llm_api_key') or d.get('llm_api_key_enc') or d.get('api_key') or d.get('deepseek_api_key') or '')).strip(); sys.exit(0 if k else 1)"
if errorlevel 1 (
  set "SIU_DEMO=1"
  echo [SIU] 未检测到 API Key，已进入演示模式（合成数据）；填好 Key 后重开本窗口即进入完整模式
)

rem ---- 4) 启动后端（保留控制台窗口，便于查看日志与报错）----
start "SIU proxy（保持本窗口打开）" /min cmd /c "python siu_deepseek_proxy.py & echo. & echo [SIU] 后端已退出，详见上方报错 & pause"

rem ---- 5) 等待健康检查通过（最多约 20 秒）----
powershell -NoProfile -Command "$ok=$false; for($i=0;$i -lt 20;$i++){ try{ $r=Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:%SIU_PROXY_PORT%/health' -TimeoutSec 1; if($r.StatusCode -eq 200){$ok=$true;break} }catch{}; Start-Sleep -Milliseconds 1000 }; if(-not $ok){exit 1}"
if errorlevel 1 (
  echo [SIU] 后端健康检查超时，可能仍在启动；稍后手动访问 %SIU_URL%
)

:open
start "" "%SIU_URL%"
