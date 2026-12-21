# wecheat Windows 零依赖一键安装脚本（直接安装独立预编译包，无需 Python / pip）
# 用法: irm https://raw.githubusercontent.com/leedalei/wecheat/main/scripts/install.ps1 | iex
$ErrorActionPreference = "Stop"

$Repo = if ($env:WECHEAT_REPO) { $env:WECHEAT_REPO } else { "leedalei/wecheat" }
$Version = if ($env:WECHEAT_VERSION) { $env:WECHEAT_VERSION } else { "latest" }
$InstallRoot = if ($env:WECHEAT_HOME) { $env:WECHEAT_HOME } else { Join-Path $env:LOCALAPPDATA "wecheat" }
$AssetName = "wecheat-windows-x64.zip"

$ApiUrl = if ($Version -eq "latest") {
    "https://api.github.com/repos/$Repo/releases/latest"
} else {
    "https://api.github.com/repos/$Repo/releases/tags/$Version"
}

Write-Host "=> 正在查询 $Repo ($Version) 最新 Windows 独立安装包..."
$Release = Invoke-RestMethod -Uri $ApiUrl -Headers @{ "Accept" = "application/vnd.github+json"; "User-Agent" = "wecheat-installer" }
$Asset = $Release.assets | Where-Object { $_.name -eq $AssetName } | Select-Object -First 1
if (-not $Asset) {
    throw "未在 Release 中找到 $AssetName，请访问 https://github.com/$Repo/releases 查看发布状态。"
}

$TmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("wecheat-install-" + [System.Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $TmpDir -Force | Out-Null

try {
    $ZipPath = Join-Path $TmpDir $AssetName
    Write-Host "=> 正在下载 $AssetName（零 Python 依赖独立包）..."
    Invoke-WebRequest -Uri $Asset.browser_download_url -OutFile $ZipPath

    Write-Host "=> 正在解压安装到 $InstallRoot ..."
    $ExtractDir = Join-Path $TmpDir "extract"
    Expand-Archive -Path $ZipPath -DestinationPath $ExtractDir -Force

    if (Test-Path $InstallRoot) {
        Remove-Item -Path $InstallRoot -Recurse -Force
    }
    New-Item -ItemType Directory -Path (Split-Path $InstallRoot -Parent) -Force | Out-Null
    $Unpacked = Join-Path $ExtractDir "wecheat"
    if (Test-Path $Unpacked) {
        Move-Item -Path $Unpacked -Destination $InstallRoot
    } else {
        Move-Item -Path $ExtractDir -Destination $InstallRoot
    }

    # 自动写入当前用户 PATH 并立即在当前窗口生效
    $UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $Parts = if ($UserPath) { $UserPath.Split(";") | Where-Object { $_ } } else { @() }
    if ($Parts -notcontains $InstallRoot) {
        $NewPath = (($Parts + $InstallRoot) -join ";")
        [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
    }
    if (($env:Path.Split(";")) -notcontains $InstallRoot) {
        $env:Path = "$InstallRoot;$env:Path"
    }

    $Exe = Join-Path $InstallRoot "wecheat.exe"
    try { & $Exe install-skill | Out-Null } catch {}

    Write-Host ""
    Write-Host "✓ wecheat 安装完成（零 Python 依赖）：$Exe" -ForegroundColor Green
    Write-Host ""
    Write-Host "下一步："
    Write-Host "  1. 环境体检：  wecheat init --check"
    Write-Host "  2. 一键初始化：wecheat init"
    Write-Host "  3. 开始使用：  wecheat list  或  wecheat tui"
} finally {
    if (Test-Path $TmpDir) {
        Remove-Item -Path $TmpDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
