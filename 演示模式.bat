@echo off
chcp 65001 >nul
rem SIU 演示模式启动器：SIU_DEMO=1，本地假模型 + 合成演示数据，不需要 API Key。
cd /d "%~dp0"

set "SIU_DEMO=1"
rem 端口可用环境变量 SIU_PROXY_PORT 覆盖；未设置时默认从 8787 起找空闲端口
if not defined SIU_PROXY_PORT set "SIU_PROXY_PORT=8787"
set "SIU_URL=http://127.0.0.1:%SIU_PROXY_PORT%/"

echo ============================================================
echo  [SIU] 演示模式：使用本地假模型与合成演示数据，不需要 API Key。
echo  演示数据写入独立演示目录，不读写你的真实状态；关闭本窗口即结束。
echo ============================================================
echo.

rem ---- 0) Python：优先随包 runtime，其次系统 python，再退 py -3 ----
set "SIU_PY="
if exist "runtime\python\python.exe" set "SIU_PY=runtime\python\python.exe"
if not defined SIU_PY (
  python -c "import sys" >nul 2>nul
  if not errorlevel 1 set "SIU_PY=python"
)
if not defined SIU_PY (
  py -3 -c "import sys" >nul 2>nul
  if not errorlevel 1 set "SIU_PY=py -3"
)
if not defined SIU_PY (
  echo [SIU] 未找到 Python：请安装 Python 3.10 或更高版本（安装时勾选 "Add python.exe to PATH"），
  echo        或使用发行版 zip 自带的 runtime\python。下载 https://www.python.org/downloads/windows/
  pause
  exit /b 1
)
%SIU_PY% -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 10) else 1)"
if errorlevel 1 (
  echo [SIU] 需要 Python 3.10 或更高版本；当前版本过低，请升级后重试。
  %SIU_PY% -c "import sys; print('当前版本：', sys.version.split()[0])"
  pause
  exit /b 1
)

rem ---- 1) 端口：本机已有 SIU 就复用；被别的程序占了就顺延 ----
set "SIU_PICK="
for /f "usebackq delims=" %%R in (`%SIU_PY% "tools\siu_port_probe.py" %SIU_PROXY_PORT%`) do set "SIU_PICK=%%R"
if "%SIU_PICK%"=="NONE" goto portfail
if "%SIU_PICK%"=="" goto portfail
for /f "tokens=1,2" %%A in ("%SIU_PICK%") do (
  set "SIU_MODE=%%A"
  set "SIU_PORT=%%B"
)
if /i "%SIU_MODE%"=="REUSE" (
  set "SIU_URL=http://127.0.0.1:%SIU_PORT%/"
  echo [SIU] 端口 %SIU_PORT% 上已有 SIU 在运行，直接打开现有实例
  goto open
)
if not "%SIU_PORT%"=="%SIU_PROXY_PORT%" echo [SIU] 端口 %SIU_PROXY_PORT% 被其他程序占用，改用 %SIU_PORT%
set "SIU_PROXY_PORT=%SIU_PORT%"
set "SIU_URL=http://127.0.0.1:%SIU_PORT%/"

rem ---- 3) 启动后端（SIU_DEMO=1 随进程环境传入）----
start "SIU 演示模式（保持本窗口打开）" /min cmd /c "set SIU_DEMO=1&& %SIU_PY% siu_deepseek_proxy.py & echo. & echo [SIU] 演示后端已退出，详见上方报错 & pause"

rem ---- 4) 等待健康检查通过（最多约 30 秒）----
%SIU_PY% "tools\siu_wait_health.py" %SIU_PROXY_PORT% 30
if errorlevel 1 (
  echo [SIU] 后端健康检查超时：请查看那个最小化的「SIU 演示模式」窗口里的报错，或稍后手动访问 %SIU_URL%
  pause
  exit /b 1
)

:open
start "" "%SIU_URL%"
exit /b 0

:portfail
echo [SIU] 8787 起的 20 个端口都被占用：请先关掉占用端口的程序，或设置环境变量 SIU_PROXY_PORT 指定端口。
pause
exit /b 1
