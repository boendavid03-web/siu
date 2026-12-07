<#
.SYNOPSIS
  SIU Windows 发布包构建脚本（alpha 产品化线）。

.DESCRIPTION
  两种打包分支：

  分支 A —— PyInstaller（可选）
    当本机安装了 PyInstaller 且显式传入 -UsePyInstaller 时走这条：
    先用 PyInstaller 把桌面启动器（SIU桌面版.pyw）打成单目录可执行产物，
    再与前端资产一起复制进暂存目录入包。
    命令骨架（在脚本 Build-PyInstaller 分支内）：
      pyinstaller --noconfirm --clean --windowed `
        --distpath <build-dir>\pyi-dist `
        --workpath  <build-dir>\pyi-work `
        <root>\SIU桌面版.pyw

  分支 B —— 纯 zip（默认兜底）
    不依赖 PyInstaller：把脚本 / 前端 / 图标 / 配置复制到暂存目录，
    再用 Compress-Archive 压成 `packaging\dist\SIU-<version>.zip`。
    本机没装 PyInstaller 时自动走这条；装了但没传 -UsePyInstaller 也走这条，
    因为纯 zip 是确定性最强的兜底产物。

  -DryRun：只打印将入包的文件清单、排除规则与最终 zip 路径，
           不复制文件、不压缩、不写 dist。

.NOTES
  排除清单（真实用户数据 / 历史备份，绝不进包）：
    目录：user_states\  user_memory\  studio_data\  avatars\  __pycache__\
    文件：*.bak  *.tmp  *.log  backup_*  backup_before_*
#>

[CmdletBinding()]
param(
    [string]$Version = "2.2.1",

    # 显式要求走 PyInstaller 分支（未安装则回退纯 zip 并提示）。
    [switch]$UsePyInstaller,

    # 只打印清单，不打包。
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

# ---------------------------------------------------------------------------
# 路径解析：脚本位于 <root>\packaging\build_windows.ps1，root 为上一级。
# ---------------------------------------------------------------------------
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root      = Resolve-Path (Join-Path $ScriptDir "..")
$DistDir   = Join-Path $ScriptDir "dist"
$BuildDir  = Join-Path $ScriptDir "build"
$ZipPath   = Join-Path $DistDir "SIU-$Version.zip"

# 目录片段命中即排除（小写比对）。
$ExcludedDirNames = @("user_states", "user_memory", "studio_data", "avatars", "__pycache__")
# 文件名通配命中即排除。
$ExcludedPatterns = @("*.bak", "*.tmp", "*.log", "backup_*", "backup_before_*")

function Test-Excluded {
    param([string]$RelativePath)
    $segments = $RelativePath -split "[/\\]"
    foreach ($seg in $segments) {
        if ($ExcludedDirNames -contains $seg.ToLower()) { return $true }
    }
    foreach ($pattern in $ExcludedPatterns) {
        if ($RelativePath -like $pattern) { return $true }
    }
    return $false
}

# ---------------------------------------------------------------------------
# 收集入包文件清单。
# 包含：顶层 *.py / *.pyw、SIU对话原型.html、sw.js、personas.json、icons\ 全部。
# ---------------------------------------------------------------------------
function Get-IncludedFiles {
    $files = New-Object System.Collections.Generic.List[object]

    $rootFiles = @()
    $rootFiles += Get-ChildItem -File -Path $Root -Filter "*.py"  -ErrorAction SilentlyContinue
    $rootFiles += Get-ChildItem -File -Path $Root -Filter "*.pyw" -ErrorAction SilentlyContinue

    foreach ($name in @("SIU对话原型.html", "sw.js", "personas.json")) {
        $candidate = Join-Path $Root $name
        if (Test-Path -LiteralPath $candidate) {
            $rootFiles += Get-Item -LiteralPath $candidate
        }
    }

    $iconsDir = Join-Path $Root "icons"
    if (Test-Path -LiteralPath $iconsDir) {
        $rootFiles += Get-ChildItem -Recurse -File -Path $iconsDir
    }

    foreach ($file in $rootFiles) {
        $relative = $file.FullName.Substring($Root.Path.Length).TrimStart("/", "\")
        if (Test-Excluded -RelativePath $relative) { continue }
        $files.Add($file)
    }
    return $files
}

$included = Get-IncludedFiles

# ---------------------------------------------------------------------------
# DryRun：打印清单 + 排除规则 + 摘要，然后退出（不写任何产物）。
# ---------------------------------------------------------------------------
Write-Host "=== SIU Windows 打包 DryRun ==="
Write-Host "版本      : $Version"
Write-Host "仓库根    : $Root"
Write-Host "目标 zip  : $ZipPath"
Write-Host ""
Write-Host "--- 排除规则 ---"
Write-Host "目录: $($ExcludedDirNames -join ', ')"
Write-Host "文件: $($ExcludedPatterns -join ', ')"
Write-Host ""
Write-Host "--- 入包清单（$($included.Count) 个文件）---"
foreach ($file in $included) {
    $relative = $file.FullName.Substring($Root.Path.Length).TrimStart("/", "\")
    $sizeKb = [math]::Round($file.Length / 1KB, 1)
    Write-Host ("  {0,-50} {1,8} KB" -f $relative, $sizeKb)
}
Write-Host ""
Write-Host "清单合计: $($included.Count) 个文件；DryRun 未复制、未压缩、未写 dist。"

if ($DryRun) {
    return
}

# ---------------------------------------------------------------------------
# 分支选择：A=PyInstaller（需 -UsePyInstaller 且本机可用），B=纯 zip。
# ---------------------------------------------------------------------------
$pyinstaller = Get-Command pyinstaller -ErrorAction SilentlyContinue
$usePyi = $false
if ($UsePyInstaller -and $pyinstaller) {
    $usePyi = $true
} elseif ($UsePyInstaller -and -not $pyinstaller) {
    Write-Warning "未检测到 pyinstaller 命令，回退到纯 zip 分支。"
}

New-Item -ItemType Directory -Force -Path $DistDir | Out-Null
New-Item -ItemType Directory -Force -Path $BuildDir | Out-Null

if ($usePyi) {
    # 分支 A：PyInstaller 构建可执行产物，再并入暂存目录。
    # 注意：本分支只负责把启动器打成单目录 exe；前端资产仍走下面的复制流程。
    $pyiDist = Join-Path $BuildDir "pyi-dist"
    $pyiWork = Join-Path $BuildDir "pyi-work"
    & $pyinstaller.Source --noconfirm --clean --windowed `
        --distpath $pyiDist `
        --workpath $pyiWork `
        (Join-Path $Root "SIU桌面版.pyw")
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller 构建失败（退出码 $LASTEXITCODE）。"
    }
}

# 分支 B（默认，或 A 之后的资产归集）：复制资产到暂存目录并压缩。
$stage = Join-Path $BuildDir "stage\SIU-$Version"
if (Test-Path -LiteralPath $stage) {
    Remove-Item -Recurse -Force -LiteralPath $stage
}
New-Item -ItemType Directory -Force -Path $stage | Out-Null

foreach ($file in $included) {
    $relative = $file.FullName.Substring($Root.Path.Length).TrimStart("/", "\")
    $target = Join-Path $stage $relative
    $targetParent = Split-Path -Parent $target
    if (-not (Test-Path -LiteralPath $targetParent)) {
        New-Item -ItemType Directory -Force -Path $targetParent | Out-Null
    }
    Copy-Item -LiteralPath $file.FullName -Destination $target
}

if (Test-Path -LiteralPath $ZipPath) {
    Remove-Item -Force -LiteralPath $ZipPath
}
Compress-Archive -Path $stage -DestinationPath $ZipPath -CompressionLevel Optimal

$zipInfo = Get-Item -LiteralPath $ZipPath
Write-Host ""
Write-Host "=== 打包完成 ==="
Write-Host "产物: $($zipInfo.FullName)"
Write-Host ("大小: {0} KB" -f [math]::Round($zipInfo.Length / 1KB, 1))
