$ErrorActionPreference = 'SilentlyContinue'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$log = Join-Path $root 'watchdog.log'
$port = 8787
$pidFile = Join-Path $root 'watchdog_daemon.pid'
$startupVbs = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\SIU Watchdog.vbs'
$daemonHiddenVbs = Join-Path $root 'siu_daemon_hidden.vbs'
$watchdogHiddenVbs = Join-Path $root 'siu_watchdog_hidden.vbs'

function Write-Log([string]$message) {
  $line = '[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $message
  Add-Content -LiteralPath $log -Value $line -Encoding UTF8
}

function Test-Proxy {
  $resp = & curl.exe -s --max-time 6 "http://127.0.0.1:$port/health" 2>$null
  return ($LASTEXITCODE -eq 0 -and $resp -match '"ok"\s*:\s*true')
}

# 用户选择了「退出 SIU（停止后台）」：暂停标记存在时，守护链路一律不再拉起。
$pauseFlag = Join-Path $root 'siu_background.off'
if (Test-Path -LiteralPath $pauseFlag) {
  Write-Log 'GUARD background paused by user (siu_background.off present); skip restart'
  exit 0
}

$healthy = Test-Proxy
if (-not $healthy) {
  Write-Log 'GUARD proxy down; invoking watchdog'
  Start-Process -FilePath 'wscript.exe' -ArgumentList ('"' + $watchdogHiddenVbs + '"') -WorkingDirectory $root -WindowStyle Hidden
}

$daemonAlive = $false
if (Test-Path -LiteralPath $pidFile) {
  $daemonPid = [int](Get-Content -LiteralPath $pidFile -ErrorAction SilentlyContinue)
  if ($daemonPid -and (Get-Process -Id $daemonPid -ErrorAction SilentlyContinue)) {
    $daemonAlive = $true
  }
}

if (-not $daemonAlive) {
  Write-Log 'GUARD watchdog daemon not alive; starting'
  if (Test-Path -LiteralPath $startupVbs) {
    Start-Process -FilePath 'wscript.exe' -ArgumentList ('"' + $startupVbs + '"')
  } else {
    Start-Process -FilePath 'wscript.exe' -ArgumentList ('"' + $daemonHiddenVbs + '"') -WorkingDirectory $root -WindowStyle Hidden
  }
}
