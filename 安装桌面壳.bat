@echo off
chcp 65001 >nul
rem SIU 桌面壳安装器：在本目录建 desktop_venv 并安装 PySide6（需要联网）。
rem 装好后「启动SIU桌面版.vbs」会自动优先使用 desktop_venv 里的解释器。
cd /d "%~dp0"

echo [SIU] 检查 Python...
python -c "import sys" >nul 2>nul
if errorlevel 1 (
  echo [SIU] 未找到系统 Python：发行包自带的 runtime\python 可直接双击「启动SIU桌面版.vbs」用浏览器窗口。
  echo       若要托盘桌面窗口，请安装 Python 3.10+（勾选 Add Python to PATH）后重跑本脚本。
  pause
  exit /b 1
)
python -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 10) else 1)"
if errorlevel 1 (
  echo [SIU] 需要 Python 3.10 或更高版本，当前版本过低，请升级后重试。
  pause
  exit /b 1
)

if not exist "desktop_venv\Scripts\python.exe" (
  echo [SIU] 创建独立环境 desktop_venv（不会影响系统 Python）...
  python -m venv desktop_venv
  if errorlevel 1 (
    echo [SIU] 创建虚拟环境失败，请检查 Python 安装是否完整。
    pause
    exit /b 1
  )
)

echo [SIU] 安装 PySide6（首次约 100-200MB，需要联网）...
"desktop_venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>nul
"desktop_venv\Scripts\python.exe" -m pip install PySide6
if errorlevel 1 (
  echo.
  echo [SIU] 安装失败：多半是网络问题。若有代理，先设置 HTTPS_PROXY 再重试，例如：
  echo       set HTTPS_PROXY=http://127.0.0.1:端口
  pause
  exit /b 1
)

"desktop_venv\Scripts\python.exe" -c "import PySide6, PySide6.QtWebEngineWidgets; print('[SIU] PySide6', PySide6.__version__, '已就绪')"
if errorlevel 1 (
  echo [SIU] PySide6 安装后仍无法导入，请把上面的报错发给开发者。
  pause
  exit /b 1
)

echo.
echo [SIU] 完成：以后双击「启动SIU桌面版.vbs」就是用桌面窗口（托盘常驻）。
echo       想用浏览器界面请双击「启动SIU对话.bat」。
pause
