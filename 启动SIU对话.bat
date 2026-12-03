@echo off
rem SIU launcher v2: skip if proxy already running; keep error window open.
cd /d "%~dp0"
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8787 -State Listen -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }" >nul 2>nul
if not errorlevel 1 goto open
where python >nul 2>nul
if errorlevel 1 (
  echo [SIU] Python not found in PATH. Install Python 3.10+ and retry.
  pause
  exit /b 1
)
start "SIU proxy (keep this window open)" /min cmd /c "python siu_deepseek_proxy.py & echo. & echo [SIU] proxy exited, see error above & pause"
timeout /t 3 >nul
:open
for %%f in ("*.html") do start "" "%%f"