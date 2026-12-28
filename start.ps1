# CCDesk Windows 启动脚本：检查 Python 3.11+，后台启动 server.py，待 /ping 正常后打开浏览器
$ErrorActionPreference = 'Stop'
$Here = $PSScriptRoot
Set-Location -LiteralPath $Here

$Port = if ($env:CS_PORT) { $env:CS_PORT } else { '47821' }
if ($Port -notmatch '^[0-9]{1,5}$' -or [int]$Port -lt 1 -or [int]$Port -gt 65535) {
    Write-Host '端口无效' -ForegroundColor Red
    exit 1
}
$Port = [int]$Port
$env:CS_PORT = "$Port"
$Url = "http://127.0.0.1:$Port/"
$LogOut = Join-Path $Here 'server.log'
$LogErr = Join-Path $Here 'server.err.log'

# 绕过系统代理检查本机回环服务
function Test-ServerUp {
    try {
        $req = [System.Net.HttpWebRequest]::Create("${Url}ping")
        $req.Proxy = $null
        $req.AllowAutoRedirect = $false
        $req.Timeout = 1000
        $req.ReadWriteTimeout = 2000
        $resp = $req.GetResponse()
        try {
            if ([int]$resp.StatusCode -ne 200 -or $resp.ContentLength -ne 15) { return $false }
            $reader = [IO.StreamReader]::new($resp.GetResponseStream(), [Text.Encoding]::UTF8)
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
    if ($env:CCDESK_NO_BROWSER -ne '1') { Start-Process $Url }
    exit 0
}

$probe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $Port)
try {
    $probe.ExclusiveAddressUse = $true
    $probe.Start()
} catch {
    Write-Host "端口 $Port 已被占用或不可用" -ForegroundColor Red
    exit 1
} finally {
    $probe.Stop()
}

function Is-StoreStub([string]$Path) {
    if (-not $Path) { return $true }
    return ($Path -like '*\Microsoft\WindowsApps\*')
}

function Test-Python311([string]$Exe, [string[]]$PrefixArgs) {
    if (-not $Exe -or (Is-StoreStub $Exe)) { return $null }
    try {
        # 只让 ASCII 经过 Windows PowerShell 的控制台代码页。
        $code = 'import base64,sys;sys.exit(1) if sys.version_info<(3,11) else print(base64.b64encode(sys.executable.encode()).decode())'
        $probeArgs = @($PrefixArgs) + @('-I', '-X', 'utf8', '-c', $code)
        $out = & $Exe @probeArgs 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
        $realExe = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($out))
        if (-not (Is-StoreStub $realExe) -and (Test-Path -LiteralPath $realExe -PathType Leaf)) {
            return $realExe
        }
    } catch {}
    return $null
}

function Find-Python {
    # 优先用压缩包自带的 Python。不用 pythonw：由 sys.executable 拉起的交互终端会没有标准流。
    $bundled = Join-Path $Here 'python\python.exe'
    if (Test-Path -LiteralPath $bundled -PathType Leaf) {
        $hit = Test-Python311 $bundled @()
        if ($hit) { return $hit }
    }
    foreach ($name in @('python.exe', 'python3.exe')) {
        foreach ($cmd in (Get-Command $name -All -ErrorAction SilentlyContinue)) {
            $hit = Test-Python311 $cmd.Source @()
            if ($hit) { return $hit }
        }
    }
    $pyCmd = Get-Command 'py.exe' -ErrorAction SilentlyContinue
    if ($pyCmd) {
        $hit = Test-Python311 $pyCmd.Source @('-3')
        if ($hit) { return $hit }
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

# pythonw 会让以后由 sys.executable 拉起的交互终端也没有标准流。
try {
    $proc = Start-Process -FilePath $Py `
        -ArgumentList '-X utf8 -u server.py' `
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
        if ($env:CCDESK_NO_BROWSER -ne '1') { Start-Process $Url }
        exit 0
    }
    if ($proc.HasExited) { break }
    Start-Sleep -Milliseconds 100
}

$reason = ''
foreach ($lf in @($LogErr, $LogOut)) {
    if (Test-Path -LiteralPath $lf) {
        $tail = (Get-Content -LiteralPath $lf -Encoding UTF8 -Tail 5 -ErrorAction SilentlyContinue) -join "`n"
        if ($tail.Trim()) { $reason = $tail.Trim(); break }
    }
}
if (-not $reason) { $reason = '后台服务未能及时响应 /ping' }
Write-Host "启动失败：$reason" -ForegroundColor Red
exit 1
