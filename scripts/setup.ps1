$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$taskRoot = Split-Path -Parent $PSScriptRoot
$taskVenv = Join-Path $taskRoot '.venv'
$taskPython = Join-Path $taskVenv 'Scripts\python.exe'
$taskCache = Join-Path $taskRoot '.cache'
$taskTools = Join-Path $taskRoot '.tools'

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed: $Program (exit $LASTEXITCODE)" }
}

function Get-WindowsArch {
    $raw = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
    if ($raw -match 'ARM64') { return 'arm64' }
    return 'x64'
}

function Test-Python312 {
    param([string]$Exe, [string[]]$PrefixArgs = @(), [switch]$RequireVenv)
    try {
        $check = if ($RequireVenv) {
            'import sys, venv, ensurepip; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)'
        } else {
            'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)'
        }
        $allArgs = @($PrefixArgs) + @('-c', $check)
        & $Exe @allArgs *> $null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Find-SystemPython312 {
    $pyLauncher = Get-Command 'py' -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        if (Test-Python312 -Exe $pyLauncher.Source -PrefixArgs @('-3.12') -RequireVenv) {
            return @{ Exe = $pyLauncher.Source; Args = @('-3.12') }
        }
        if (Test-Python312 -Exe $pyLauncher.Source -PrefixArgs @('-3') -RequireVenv) {
            return @{ Exe = $pyLauncher.Source; Args = @('-3') }
        }
    }
    foreach ($name in @('python', 'python3')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd -and (Test-Python312 -Exe $cmd.Source -RequireVenv)) {
            return @{ Exe = $cmd.Source; Args = @() }
        }
    }
    return $null
}

function Ensure-PortableUv {
    $uvCmd = Get-Command 'uv' -ErrorAction SilentlyContinue
    if ($uvCmd) { return $uvCmd.Source }

    $localUv = Join-Path $taskTools 'uv\uv.exe'
    if (Test-Path -LiteralPath $localUv) { return $localUv }

    $arch = Get-WindowsArch
    $uvTarget = if ($arch -eq 'arm64') { 'uv-aarch64-pc-windows-msvc.zip' } else { 'uv-x86_64-pc-windows-msvc.zip' }
    $uvUrl = if ($env:YANTAI_UV_URL) { $env:YANTAI_UV_URL } else { "https://github.com/astral-sh/uv/releases/latest/download/$uvTarget" }

    New-Item -ItemType Directory -Force -Path $taskCache | Out-Null
    $uvDir = Join-Path $taskTools 'uv'
    New-Item -ItemType Directory -Force -Path $uvDir | Out-Null
    $zipPath = Join-Path $taskCache $uvTarget

    Write-Host "[砚台] 未检测到 Python 3.12+，正在下载便携版 uv 自动安装独立 Python 3.12（不修改系统环境）..." -ForegroundColor Yellow
    Invoke-WebRequest -Uri $uvUrl -OutFile $zipPath -UseBasicParsing
    Expand-Archive -LiteralPath $zipPath -DestinationPath $uvDir -Force
    $found = Get-ChildItem -LiteralPath $uvDir -Filter 'uv.exe' -Recurse | Select-Object -First 1
    if (-not $found) { throw 'Failed to locate uv.exe after extracting portable archive.' }
    if ($found.FullName -ne $localUv) {
        Copy-Item -LiteralPath $found.FullName -Destination $localUv -Force
    }
    return $localUv
}

function Test-Node20Plus {
    param([string]$NodeExe)
    try {
        $ok = & $NodeExe -p "parseInt(process.versions.node.split('.')[0], 10) >= 20 ? 'ok' : 'old'" 2>$null
        return ($LASTEXITCODE -eq 0 -and ($ok -join '').Trim() -eq 'ok')
    } catch {
        return $false
    }
}

function Ensure-NodeOnPath {
    # 1. Check previously downloaded portable Node in .tools/node
    $portableNodeRoot = Join-Path $taskTools 'node'
    if (Test-Path -LiteralPath $portableNodeRoot) {
        $portableNode = Get-ChildItem -LiteralPath $portableNodeRoot -Filter 'node.exe' -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($portableNode -and (Test-Node20Plus -NodeExe $portableNode.FullName)) {
            $nodeDir = $portableNode.DirectoryName
            $env:PATH = "$nodeDir;$env:PATH"
            return
        }
    }

    # 2. Check system Node 20+ and npm
    $sysNode = Get-Command 'node' -ErrorAction SilentlyContinue
    $sysNpm = Get-Command 'npm.cmd' -ErrorAction SilentlyContinue
    if ($sysNode -and $sysNpm -and (Test-Node20Plus -NodeExe $sysNode.Source)) {
        return
    }

    # 3. Auto-download official portable Node 22 LTS into .tools/node with SHA-256 verification
    $arch = Get-WindowsArch
    $suffix = if ($arch -eq 'arm64') { 'win-arm64.zip' } else { 'win-x64.zip' }
    $mirrors = @()
    if ($env:YANTAI_NODE_BASE_URL) {
        $mirrors += $env:YANTAI_NODE_BASE_URL.TrimEnd('/')
    } else {
        $mirrors += 'https://nodejs.org/dist/latest-v22.x'
        $mirrors += 'https://npmmirror.com/mirrors/node/latest-v22.x'
    }

    New-Item -ItemType Directory -Force -Path $taskCache | Out-Null
    New-Item -ItemType Directory -Force -Path $portableNodeRoot | Out-Null

    $selectedBase = $null
    $fileName = $null
    $expectedHash = $null
    $pattern = "^([0-9a-fA-F]{64})\s+(node-v22\.\d+\.\d+-" + [Regex]::Escape($suffix) + ")$"

    Write-Host "[砚台] 未检测到 Node.js 20+，正在自动下载便携版 Node.js 22 到 .tools/node（不修改系统环境）..." -ForegroundColor Yellow
    foreach ($base in $mirrors) {
        try {
            $resp = Invoke-WebRequest -Uri "$base/SHASUMS256.txt" -UseBasicParsing -TimeoutSec 20
            foreach ($line in ($resp.Content -split "`r?`n")) {
                if ($line -match $pattern) {
                    $expectedHash = $Matches[1].ToLowerInvariant()
                    $fileName = $Matches[2]
                    $selectedBase = $base
                    break
                }
            }
            if ($fileName) { break }
        } catch {
            Write-Host "[砚台] 镜像 $base 不可达，尝试备用镜像..." -ForegroundColor DarkYellow
        }
    }
    if (-not $fileName) {
        throw '无法获取 Node.js 22 下载清单，请检查网络连接或手动安装 Node.js 22+。'
    }

    $zipPath = Join-Path $taskCache $fileName
    $needDownload = $true
    if (Test-Path -LiteralPath $zipPath) {
        $existingHash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($existingHash -eq $expectedHash) { $needDownload = $false }
    }
    if ($needDownload) {
        Write-Host "[砚台] 正在下载 $fileName ..." -ForegroundColor Cyan
        Invoke-WebRequest -Uri "$selectedBase/$fileName" -OutFile $zipPath -UseBasicParsing
        $actualHash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actualHash -ne $expectedHash) {
            Remove-Item -LiteralPath $zipPath -Force -ErrorAction SilentlyContinue
            throw "Node.js 压缩包校验失败（SHA-256 不匹配）：$fileName"
        }
    }

    Write-Host "[砚台] 正在解压便携版 Node.js..." -ForegroundColor Cyan
    Expand-Archive -LiteralPath $zipPath -DestinationPath $portableNodeRoot -Force
    $portableNode = Get-ChildItem -LiteralPath $portableNodeRoot -Filter 'node.exe' -Recurse | Select-Object -First 1
    if (-not $portableNode) { throw 'Failed to locate node.exe after extracting portable Node archive.' }
    $env:PATH = "$($portableNode.DirectoryName);$env:PATH"
}

Push-Location $taskRoot
try {
    $taskRequirements = if (Test-Path -LiteralPath 'backend/requirements.lock.txt') { 'backend/requirements.lock.txt' } else { 'backend/requirements.txt' }

    # 1. Provision Python 3.12 virtual environment and install backend dependencies
    $hasValidVenv = (Test-Path -LiteralPath $taskPython) -and (Test-Python312 -Exe $taskPython)
    $usedUv = $false
    if (-not $hasValidVenv) {
        if (Test-Path -LiteralPath $taskVenv) {
            Remove-Item -LiteralPath $taskVenv -Recurse -Force
        }
        $sysPy = Find-SystemPython312
        if ($sysPy) {
            Write-Host "[砚台] 使用本机 Python 创建虚拟环境 .venv ..." -ForegroundColor Cyan
            Invoke-Checked -Program $sysPy.Exe -Arguments ($sysPy.Args + @('-m', 'venv', $taskVenv))
        } else {
            $uvExe = Ensure-PortableUv
            $env:UV_PYTHON_INSTALL_DIR = Join-Path $taskTools 'python'
            $env:UV_CACHE_DIR = Join-Path $taskCache 'uv'
            Write-Host "[砚台] 正在通过便携版 uv 安装独立 Python 3.12 并创建 .venv ..." -ForegroundColor Cyan
            Invoke-Checked -Program $uvExe -Arguments @('venv', '--python', '3.12', '--seed', $taskVenv)
            $usedUv = $true
        }
    }

    Write-Host "[砚台] 正在安装后端依赖..." -ForegroundColor Cyan
    if ($usedUv) {
        $uvExe = Ensure-PortableUv
        $env:UV_CACHE_DIR = Join-Path $taskCache 'uv'
        Invoke-Checked -Program $uvExe -Arguments @('pip', 'install', '--python', $taskPython, '-r', $taskRequirements)
    } else {
        Invoke-Checked -Program $taskPython -Arguments @('-m', 'pip', 'install', '--disable-pip-version-check', '--cache-dir', (Join-Path $taskCache 'pip'), '-r', $taskRequirements)
    }

    # 2. Provision Node.js and build frontend
    Ensure-NodeOnPath
    Write-Host "[砚台] 正在安装前端依赖并构建界面..." -ForegroundColor Cyan
    Push-Location (Join-Path $taskRoot 'frontend')
    try {
        $taskNpmMode = if (Test-Path -LiteralPath 'package-lock.json') { 'ci' } else { 'install' }
        Invoke-Checked -Program 'npm.cmd' -Arguments @($taskNpmMode, '--cache', (Join-Path $taskCache 'npm'), '--no-audit', '--no-fund')
        Invoke-Checked -Program 'npm.cmd' -Arguments @('run', 'build')
    } finally { Pop-Location }

    Write-Host '[砚台] 环境准备完成！运行 start.bat 即可打开写作工作台。' -ForegroundColor Green
} finally { Pop-Location }
