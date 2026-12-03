$ErrorActionPreference = 'SilentlyContinue'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$log = Join-Path $root 'watchdog.log'
$python = 'C:\Users\DBY\AppData\Local\Programs\Python\Python310\python.exe'
$proxyScript = 'siu_deepseek_proxy.py'
$port = 8787
$pause = Join-Path $root 'siu_background.off'
$pidFile = Join-Path $root 'watchdog_daemon.pid'

$mutex = New-Object System.Threading.Mutex($false, 'Local\SIUProxyWatchdog')
if (-not $mutex.WaitOne(0)) { exit 0 }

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

Set-Content -LiteralPath $pidFile -Value $PID -Encoding ASCII
Write-Log ('DAEMON started pid=' + $PID)
$lastHeartbeat = [datetime]::MinValue
$pausedLogged = $false

try {
  while ($true) {
    if (Test-Path -LiteralPath $pause) {
      if (-not $pausedLogged) {
        Write-Log 'WARN background paused by user (siu_background.off present); skip restart until flag removed'
        $pausedLogged = $true
      }
      Start-Sleep -Seconds 10
      continue
    }
    if ($pausedLogged) {
      Write-Log 'INFO pause flag removed; resuming watchdog'
      $pausedLogged = $false
    }
    if (Test-Proxy) {
      if (((Get-Date) - $lastHeartbeat).TotalMinutes -ge 60) {
        Write-Log 'OK proxy healthy'
        $lastHeartbeat = Get-Date
      }
    } else {
      Write-Log 'WARN proxy not healthy; restarting'
      Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine -match [regex]::Escape($proxyScript) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

      # 等待旧进程完全退出：端口不再监听且无匹配进程，最多 8 秒（每 0.5 秒查一次）
      $released = $false
      for ($i = 0; $i -lt 16; $i++) {
        Start-Sleep -Milliseconds 500
        $stillProc = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
          Where-Object { $_.CommandLine -and $_.CommandLine -match [regex]::Escape($proxyScript) }
        $stillPort = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
        if (-not $stillProc -and -not $stillPort) { $released = $true; break }
      }
      if (-not $released) {
        Write-Log 'WARN 端口仍被占用，跳过本轮重启，下一轮再试'
        continue
      }

      Start-Process -FilePath 'wscript.exe' -ArgumentList ('"' + (Join-Path $root 'siu_start_proxy_hidden.vbs') + '"') -WorkingDirectory $root -WindowStyle Hidden

      # 起进程后健康检查：最多重试 3 次，每次间隔 2 秒，容忍冻结/冷启动
      $healthy = $false
      for ($attempt = 1; $attempt -le 3; $attempt++) {
        Start-Sleep -Seconds 2
        if (Test-Proxy) { $healthy = $true; break }
      }
      if ($healthy) {
        Write-Log 'OK proxy restarted and healthy'
        $lastHeartbeat = Get-Date
      } else {
        Write-Log 'ERROR proxy restart failed'
      }
    }
    Start-Sleep -Seconds 120
  }
} finally {
  Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
  $mutex.ReleaseMutex()
}
