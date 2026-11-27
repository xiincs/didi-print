#Requires -Version 5.1
# 用 PyInstaller 构建 onedir 后端，供 electron-builder 放入 resources/backend。
# 用法：powershell -ExecutionPolicy Bypass -File .\scripts\build-backend.ps1

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $repoRoot 'backend'
$python = Join-Path $backend '.venv\Scripts\python.exe'

if (-not (Test-Path $python)) {
    throw '找不到 backend/.venv。请先在 backend 下创建虚拟环境并 pip install -e ".[dev,packaging]"'
}

Push-Location $backend
try {
    # 使用固定 spec：收集项、hiddenimports 和 metadata 都在 spec 中维护。
    & $python -m PyInstaller `
        --noconfirm `
        --clean `
        didi-print-backend.spec

    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller 构建失败（退出码 $LASTEXITCODE）"
    }
    Write-Host "构建完成：backend\dist\didi-print-backend"
}
finally {
    Pop-Location
}
