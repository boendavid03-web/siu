param([int]$Port = 8787, [int]$Seconds = 30)
# 等后端 /health 返回 200 且真的是 SIU（带 key_configured 字段），最多等 Seconds 秒。
$env:HTTP_PROXY = ''
$env:HTTPS_PROXY = ''
$env:ALL_PROXY = ''
$env:NO_PROXY = '127.0.0.1,localhost'

for ($i = 0; $i -lt $Seconds; $i++) {
  try {
    $r = Invoke-RestMethod -Uri ("http://127.0.0.1:$Port/health") -TimeoutSec 2
    if ($r -and ($r.ok -eq $true) -and ($null -ne $r.key_configured)) { exit 0 }
  } catch { }
  Start-Sleep -Milliseconds 1000
}
exit 1
