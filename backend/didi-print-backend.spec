# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all
from PyInstaller.utils.hooks import copy_metadata

datas = [
    ('config.example.yaml', '.'),
    ('app/content/templates', 'app/content/templates'),
    ('app/content/data', 'app/content/data'),
    ('app/web/static', 'app/web/static'),
]
binaries = []
hiddenimports = [
    'app.desktop.wechat_agent',
    'app.desktop.trace',
    'win32gui',
    'win32con',
    'win32process',
    'win32api',
    'psutil',
    # MCP 客户端（不要 collect-all mcp：会导入可选的 mcp.cli/typer）
    'mcp',
    'mcp.types',
    'mcp.client.session',
    'mcp.client.streamable_http',
    'mcp.shared.session',
    'mcp.shared.message',
]
datas += copy_metadata('mcp')
datas += copy_metadata('genai-prices')
datas += copy_metadata('pydantic-ai-slim')
datas += copy_metadata('pydantic-graph')

for package in ('uvicorn', 'pydantic_ai', 'openai', 'psutil'):
    collected = collect_all(package)
    datas += collected[0]
    binaries += collected[1]
    hiddenimports += collected[2]


a = Analysis(
    ['run_backend.py'],
    pathex=['.'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='didi-print-backend',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='didi-print-backend',
)
