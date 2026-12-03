$ErrorActionPreference = 'SilentlyContinue'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$log = Join-Path $root 'watchdog.log'
$python = 'C:\Users\DBY\AppData\Local\Programs\Python\Python310\python.exe'
$proxyScript = 'siu_deepseek_proxy.py'
$port = 8787
$pause = Join-Path $root 'siu_background.off'

function Write-Log([string]$message) {
  $line = '[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $message
  Add-Content -LiteralPath $log -Value $line -Encoding UTF8
}

function Test-Proxy {
  $listening = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $listening) { return $false }
  try {
    $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$port/health" -TimeoutSec 8 -UseBasicParsing
    return ($resp.StatusCode -eq 200 -and $resp.Content -match '"ok"\s*:\s*true')
  } catch {
    return $false
  }
}

if (-not (Test-Path -LiteralPath $python)) {
  $python = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
}
if (-not $python) {
  Write-Log 'ERROR python.exe not found'
  exit 1
}

if (Test-Path -LiteralPath $pause) {
  Write-Log 'WARN background paused by user (siu_background.off present); skip this round'
  exit 0
}

if (Test-Proxy) {
  Write-Log 'OK proxy healthy'
  exit 0
}

Write-Log 'WARN proxy not healthy; restarting'
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -and $_.CommandLine -match [regex]::Escape($proxyScript) } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

Start-Sleep -Seconds 1
$launcher = Join-Path $root 'siu_start_proxy_hidden.vbs'
Start-Process -FilePath 'wscript.exe' -ArgumentList ('"' + $launcher + '"') -WorkingDirectory $root -WindowStyle Hidden
Start-Sleep -Seconds 4

if (Test-Proxy) {
  Write-Log 'OK proxy restarted and healthy'
  exit 0
}

Write-Log 'ERROR proxy restart failed'
exit 1
