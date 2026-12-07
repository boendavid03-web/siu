param(
  [int]$StartPort = 8787,
  [int]$Tries = 20
)
# 端口探测：优先复用「本机已在跑的 SIU」，否则给出第一个空闲端口。
# 访问回环地址时清空代理环境变量，避免公司代理把 127.0.0.1 也带走。
$env:HTTP_PROXY = ''
$env:HTTPS_PROXY = ''
$env:ALL_PROXY = ''
$env:NO_PROXY = '127.0.0.1,localhost'

for ($p = $StartPort; $p -lt ($StartPort + $Tries); $p++) {
  $listening = $null -ne (Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue)
  if ($listening) {
    try {
      $r = Invoke-RestMethod -Uri ("http://127.0.0.1:$p/health") -TimeoutSec 2
      if ($r -and ($r.ok -eq $true) -and ($null -ne $r.key_configured)) {
        "REUSE $p"
        exit 0
      }
    } catch { }
    continue
  }
  "USE $p"
  exit 0
}
"NONE"
exit 1
