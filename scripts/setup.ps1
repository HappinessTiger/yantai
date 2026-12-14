$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
$taskPython = Join-Path $taskRoot '.venv\Scripts\python.exe'
$taskCache = Join-Path $taskRoot '.cache'

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed: $Program (exit $LASTEXITCODE)" }
}

Push-Location $taskRoot
try {
    if (-not (Get-Command python -ErrorAction SilentlyContinue)) { throw 'Python 3.12 or later is required.' }
    if (-not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) { throw 'Node.js 22 or later is required.' }
    if (-not (Test-Path -LiteralPath $taskPython)) {
        Invoke-Checked -Program 'python' -Arguments @('-m', 'venv', '.venv')
    }
    $taskRequirements = if (Test-Path -LiteralPath 'backend/requirements.lock.txt') { 'backend/requirements.lock.txt' } else { 'backend/requirements.txt' }
    Invoke-Checked -Program $taskPython -Arguments @('-m', 'pip', 'install', '--disable-pip-version-check', '--cache-dir', (Join-Path $taskCache 'pip'), '-r', $taskRequirements)
    Push-Location (Join-Path $taskRoot 'frontend')
    try {
        $taskNpmMode = if (Test-Path -LiteralPath 'package-lock.json') { 'ci' } else { 'install' }
        Invoke-Checked -Program 'npm.cmd' -Arguments @($taskNpmMode, '--cache', (Join-Path $taskCache 'npm'), '--no-audit', '--no-fund')
        Invoke-Checked -Program 'npm.cmd' -Arguments @('run', 'build')
    } finally { Pop-Location }
    Write-Host 'Setup complete. Run start.bat to open the writing workbench.' -ForegroundColor Green
} finally { Pop-Location }

