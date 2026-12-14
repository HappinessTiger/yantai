param([switch]$NoBrowser, [int]$Port = 8765)
$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
$taskPython = Join-Path $taskRoot '.venv\Scripts\python.exe'
$taskDist = Join-Path $taskRoot 'frontend\dist\index.html'

Push-Location $taskRoot
try {
    $taskNeedsSetup = -not (Test-Path -LiteralPath $taskPython) -or -not (Test-Path -LiteralPath $taskDist)
    if (-not $taskNeedsSetup) {
        & $taskPython -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('PIL') else 1)"
        $taskNeedsSetup = $LASTEXITCODE -ne 0
    }
    if ($taskNeedsSetup) {
        & (Join-Path $PSScriptRoot 'setup.ps1')
    }
    $taskArguments = @((Join-Path $PSScriptRoot 'serve.py'), '--port', "$Port")
    if ($NoBrowser) { $taskArguments += '--no-browser' }
    & $taskPython @taskArguments
    if ($LASTEXITCODE -ne 0) { throw "Application exited with code $LASTEXITCODE" }
} finally { Pop-Location }

