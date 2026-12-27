# CCDesk Windows 启动脚本：检查 Python 3.11+，后台启动 server.py，待 /ping 正常后打开浏览器
$ErrorActionPreference = 'Stop'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Here

$Port = if ($env:CS_PORT) { $env:CS_PORT } else { '47821' }
$Url = "http://127.0.0.1:$Port/"
$LogOut = Join-Path $Here 'server.log'
$LogErr = Join-Path $Here 'server.err.log'

# 绕过系统代理检查本机回环服务
function Test-ServerUp {
    try {
        $req = [System.Net.HttpWebRequest]::Create("${Url}ping")
        $req.Proxy = $null
        $req.Timeout = 2000
        $req.ReadWriteTimeout = 2000
        $resp = $req.GetResponse()
        try {
            $reader = New-Object System.IO.StreamReader($resp.GetResponseStream(), [System.Text.Encoding]::UTF8)
            $text = $reader.ReadToEnd().Trim()
            return ($text -eq 'claude-sessions')
        } finally {
            $resp.Close()
        }
    } catch {
        return $false
    }
}

if (Test-ServerUp) {
    Start-Process $Url
    exit 0
}

function Is-StoreStub([string]$Path) {
    if (-not $Path) { return $true }
    return ($Path -like '*\Microsoft\WindowsApps\*')
}

function Test-Python311([string]$Exe, [string[]]$PrefixArgs) {
    if (-not $Exe -or (Is-StoreStub $Exe)) { return $null }
    try {
        $args = @($PrefixArgs) + @('-c', 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}|{sys.executable}")')
        $out = & $Exe @args 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
        $line = ($out | Select-Object -First 1).ToString().Trim()
        $parts = $line.Split('|', 2)
        if ($parts.Count -ne 2) { return $null }
        $ver = [Version]$parts[0]
        $realExe = $parts[1].Trim()
        if ($ver -ge [Version]'3.11' -and -not (Is-StoreStub $realExe) -and (Test-Path $realExe)) {
            return $realExe
        }
    } catch {}
    return $null
}

function Find-Python {
    $pyCmd = Get-Command 'py.exe' -ErrorAction SilentlyContinue
    if ($pyCmd) {
        $hit = Test-Python311 $pyCmd.Source @('-3')
        if ($hit) { return $hit }
    }
    foreach ($name in @('python.exe', 'python3.exe')) {
        foreach ($cmd in (Get-Command $name -All -ErrorAction SilentlyContinue)) {
            $hit = Test-Python311 $cmd.Source @()
            if ($hit) { return $hit }
        }
    }
    $globs = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python3*\python.exe'),
        'C:\Program Files\Python3*\python.exe'
    )
    foreach ($g in $globs) {
        foreach ($f in (Get-Item $g -ErrorAction SilentlyContinue | Sort-Object FullName -Descending)) {
            $hit = Test-Python311 $f.FullName @()
            if ($hit) { return $hit }
        }
    }
    return $null
}

$Py = Find-Python
if (-not $Py) {
    Write-Host ''
    Write-Host '未找到 Python 3.11 或更高版本。' -ForegroundColor Red
    Write-Host '请通过以下任一方式安装后再双击 start.cmd：'
    Write-Host '  1. 前往官网下载安装包：https://www.python.org/downloads/windows/'
    Write-Host '     安装时勾选 "Add python.exe to PATH"。'
    Write-Host '  2. 或在终端执行：winget install Python.Python.3.13'
    Write-Host ''
    exit 1
}

$PyDir = Split-Path -Parent $Py
$PyW = Join-Path $PyDir 'pythonw.exe'
$LaunchExe = if (Test-Path $PyW) { $PyW } else { $Py }
$ServerPy = Join-Path $Here 'server.py'

try {
    $proc = Start-Process -FilePath $LaunchExe `
        -ArgumentList @('-X', 'utf8', $ServerPy) `
        -WorkingDirectory $Here `
        -WindowStyle Hidden `
        -RedirectStandardOutput $LogOut `
        -RedirectStandardError $LogErr `
        -PassThru
} catch {
    Write-Host "启动失败：$($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

for ($i = 0; $i -lt 50; $i++) {
    if (Test-ServerUp) {
        Start-Process $Url
        exit 0
    }
    if ($proc.HasExited) { break }
    Start-Sleep -Milliseconds 100
}

$reason = ''
foreach ($lf in @($LogErr, $LogOut)) {
    if (Test-Path $lf) {
        $tail = (Get-Content $lf -Tail 5 -ErrorAction SilentlyContinue) -join "`n"
        if ($tail.Trim()) { $reason = $tail.Trim(); break }
    }
}
if (-not $reason) { $reason = '后台服务未能及时响应 /ping' }
Write-Host "启动失败：$reason" -ForegroundColor Red
exit 1
