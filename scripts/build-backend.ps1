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
    & $python -m PyInstaller `
        --noconfirm `
        --clean `
        --onedir `
        --console `
        --name didi-print-backend `
        --paths . `
        --add-data "config.example.yaml;." `
        --add-data "app/content/templates;app/content/templates" `
        --add-data "app/content/data;app/content/data" `
        --add-data "app/web/static;app/web/static" `
        --collect-all uvicorn `
        --collect-all pydantic_ai `
        --collect-all mcp `
        --copy-metadata mcp `
        --copy-metadata genai-prices `
        --copy-metadata pydantic-ai-slim `
        --copy-metadata pydantic-graph `
        run_backend.py

    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller 构建失败（退出码 $LASTEXITCODE）"
    }
    Write-Host "构建完成：backend\dist\didi-print-backend"
}
finally {
    Pop-Location
}
