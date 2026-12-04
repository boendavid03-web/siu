# SIU 2.2.1 数据回滚脚本（默认只打印，不执行）
# 用法：
#   powershell -NoProfile -File tools\rollback_2_2_1.ps1
#   powershell -NoProfile -File tools\rollback_2_2_1.ps1 -Execute
#
# 前提：
#   1. 已停止 8787 与 SIU Guard，且 8787 无监听；
#   2. 备份目录存在且 memory.db integrity_check=ok；
#   3. 代码回退到 bd9da6d 由操作者单独执行（本脚本只恢复数据）。
param(
    [switch]$Execute,
    [string]$LiveRoot = "$env:USERPROFILE\Desktop\SIU-lines\ui-prototype",
    [string]$BackupDir = "$env:USERPROFILE\Desktop\SIU-lines\upgrade_backups\2.2.1-prep-20261204-093702",
    [string]$OldCommit = 'bd9da6dcbeabc306b1e4fe0574c8978e3927365f'
)

$ErrorActionPreference = 'Stop'
$db = Join-Path $LiveRoot 'user_memory\u_85882a906e1adba4\memory.db'
$bakDb = Join-Path $BackupDir 'memory.db'

if (-not (Test-Path -LiteralPath $bakDb)) { throw "备份库不存在：$bakDb" }
if (-not (Test-Path -LiteralPath $db)) { throw "真实库不存在：$db" }

Write-Host "回滚目标：$LiveRoot"
Write-Host "备份目录：$BackupDir"
Write-Host "代码应回退到：$OldCommit"
Write-Host "步骤：停 8787 / SIU Guard -> 移走当前 memory.db(-wal/-shm) -> 恢复备份 memory.db 与 JSON -> 启动 -> /health 与数据条数校验"
Write-Host "本脚本不自动 checkout 代码，不自动启动进程。"

if (-not $Execute) {
    Write-Host "DRY-RUN：未修改任何文件。确认后加 -Execute。"
    exit 0
}

$listener = Get-NetTCPConnection -LocalPort 8787 -State Listen -ErrorAction SilentlyContinue
if ($listener) { throw "8787 仍在监听，先停止实例再回滚。" }

$quarantine = Join-Path $LiveRoot ("rollback_quarantine_" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Force -Path $quarantine | Out-Null

foreach ($name in @('memory.db', 'memory.db-wal', 'memory.db-shm')) {
    $p = Join-Path (Split-Path $db) $name
    if (Test-Path -LiteralPath $p) { Move-Item -LiteralPath $p -Destination (Join-Path $quarantine $name) }
}

Copy-Item -LiteralPath $bakDb -Destination $db

foreach ($name in @('siu_state.json', 'siu_invites.json', 'siu_rain.json', 'personas.json',
                     'siu_organize.json', 'siu_organize_last.json', 'siu_organize_seen.json',
                     'siu_push_seen.json', 'pushes_queue.json', 'siu_auth.json')) {
    $src = Join-Path $BackupDir $name
    if (Test-Path -LiteralPath $src) { Copy-Item -LiteralPath $src -Destination (Join-Path $LiveRoot $name) -Force }
}

$userStates = Join-Path $BackupDir 'user_states'
if (Test-Path -LiteralPath $userStates) {
    New-Item -ItemType Directory -Force -Path (Join-Path $LiveRoot 'user_states') | Out-Null
    Copy-Item -Path (Join-Path $userStates '*') -Destination (Join-Path $LiveRoot 'user_states') -Force
}

Write-Host "数据已恢复；当前数据已移到：$quarantine"
Write-Host "下一步：git -C `"$LiveRoot`" checkout $OldCommit，然后启动并检查 /health 与数据条数。"
