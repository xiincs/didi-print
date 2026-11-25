#Requires -Version 5.1
# 在家中 Windows 电脑上运行；请在“实际登录微信”的 Windows 用户下执行。
# 用法：
#   powershell -ExecutionPolicy Bypass -File .\collect-home-env.ps1
# 结果会保存到同目录的 home-env-时间戳.txt，请把这个文件发回。

$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$outFile = Join-Path $PSScriptRoot "home-env-$stamp.txt"

function Section($title) {
    Write-Host ""
    Write-Host "===== $title ====="
}

Start-Transcript -Path $outFile -Force | Out-Null
Write-Host "家庭打印助手 - 家中电脑环境采集"
Write-Host "时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
Write-Host "注意：本脚本只读取信息，不安装、不修改任何东西。"

Section '系统与磁盘'
Get-ComputerInfo |
    Select-Object WindowsProductName, WindowsVersion, OsBuildNumber,
        CsManufacturer, CsModel, CsTotalPhysicalMemory, CsNumberOfLogicalProcessors |
    Format-List
Get-PSDrive C |
    Select-Object Name,
        @{n = 'UsedGB'; e = { [math]::Round($_.Used / 1GB, 1) } },
        @{n = 'FreeGB'; e = { [math]::Round($_.Free / 1GB, 1) } } |
    Format-Table -AutoSize

Section '打印机'
Get-Printer |
    Select-Object Name, DriverName, PortName, PrinterStatus, Shared |
    Format-Table -AutoSize
Get-PnpDevice -Class Printer |
    Select-Object FriendlyName, Status, InstanceId |
    Format-Table -AutoSize
Get-CimInstance Win32_Printer |
    Select-Object Name, Default, WorkOffline, PrinterStatus |
    Format-Table -AutoSize
Get-Service Spooler |
    Select-Object Name, Status, StartType |
    Format-Table -AutoSize

Section '微信'
Get-Process WeChat, Weixin |
    Select-Object Name, Id, Path |
    Format-Table -AutoSize
Get-ItemProperty "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*" |
    Where-Object { $_.DisplayName -match '微信|WeChat|Weixin' } |
    Select-Object DisplayName, DisplayVersion, InstallLocation |
    Format-Table -AutoSize

$wechatDirs = @(
    "$env:USERPROFILE\Documents\WeChat Files",
    "$env:USERPROFILE\Documents\xwechat_files"
)
foreach ($dir in $wechatDirs) {
    if (Test-Path $dir) {
        Write-Host "FOUND: $dir"
        Get-ChildItem $dir -Directory |
            Select-Object -First 20 -ExpandProperty FullName
    }
    else {
        Write-Host "NOT FOUND: $dir"
    }
}
Write-Host "提示：微信 -> 设置 -> 文件管理 里可以看到实际存储路径和自动下载设置，请截图或记录。"

Section '文档转换 / 浏览器 / 字体'
Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*",
    "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*",
    "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*" |
    Where-Object { $_.DisplayName -match 'Microsoft Office|Word|LibreOffice|WPS' } |
    Select-Object DisplayName, DisplayVersion, InstallLocation |
    Format-Table -AutoSize

$toolPaths = @(
    "C:\Program Files\LibreOffice\program\soffice.exe",
    "C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "C:\Program Files\Microsoft\Edge\Application\msedge.exe"
)
foreach ($path in $toolPaths) {
    if (Test-Path $path) {
        Write-Host "FOUND: $path"
    }
}

Get-ChildItem "C:\Windows\Fonts" -Filter "Noto*" |
    Select-Object -First 10 Name |
    Format-Table -AutoSize

Section '开机自启 / 网络'
Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" |
    Format-List
Test-NetConnection api.deepseek.com -Port 443 |
    Select-Object ComputerName, RemoteAddress, RemotePort, TcpTestSucceeded |
    Format-List
Get-NetConnectionProfile |
    Select-Object Name, InterfaceAlias, NetworkCategory |
    Format-Table -AutoSize

Section '电源与登录'
powercfg /a
Get-CimInstance Win32_ComputerSystem |
    Select-Object Manufacturer, Model, PartOfDomain, UserName |
    Format-List

Stop-Transcript
Write-Host ""
Write-Host "已保存到：$outFile"
Write-Host "请把该文件发回（其中可能包含电脑名、用户名等，可按需打码）。"
