param([switch]$NoBrowser, [int]$Port = 8765)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$taskRoot = Split-Path -Parent $PSScriptRoot
$taskPython = Join-Path $taskRoot '.venv\Scripts\python.exe'
$taskDist = Join-Path $taskRoot 'frontend\dist\index.html'

Push-Location $taskRoot
try {
    $taskNeedsSetup = -not (Test-Path -LiteralPath $taskPython) -or -not (Test-Path -LiteralPath $taskDist)
    if (-not $taskNeedsSetup) {
        & $taskPython -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('PIL') else 1)" 2>$null
        $taskNeedsSetup = $LASTEXITCODE -ne 0
    }
    if ($taskNeedsSetup) {
        Write-Host '[砚台] 首次运行或缺少构建产物，正在自动准备本地运行环境...' -ForegroundColor Cyan
        & (Join-Path $PSScriptRoot 'setup.ps1')
    }
    $taskArguments = @((Join-Path $PSScriptRoot 'serve.py'), '--port', "$Port")
    if ($NoBrowser) { $taskArguments += '--no-browser' }
    & $taskPython @taskArguments
    if ($LASTEXITCODE -ne 0) { throw "Application exited with code $LASTEXITCODE" }
} finally { Pop-Location }
