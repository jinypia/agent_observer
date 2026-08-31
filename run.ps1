<#
    Launches Agent Observer using this project's own virtual environment.

    Each project in this workspace owns its Python environment, so this script
    deliberately refuses to fall back to a global interpreter -- picking up a
    different PySide6 is worse than a clear error.
#>
[CmdletBinding()]
param(
    [switch]$Once,      # print one snapshot and exit
    [switch]$Watch,     # headless live table
    [switch]$Setup,     # create the venv and install dependencies
    [switch]$Test,      # run the test suite
    [switch]$Demo       # run against invented agents (no Claude/Codex needed)
)

$ErrorActionPreference = 'Stop'
$root   = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $root '.venv\Scripts\python.exe'

if ($Setup -or -not (Test-Path $python)) {
    if (-not (Test-Path $python)) {
        Write-Host 'Creating virtual environment...' -ForegroundColor Cyan
        & py -3 -m venv (Join-Path $root '.venv')
        if (-not (Test-Path $python)) { & python -m venv (Join-Path $root '.venv') }
    }
    Write-Host 'Installing dependencies...' -ForegroundColor Cyan
    # This network intercepts TLS to PyPI; without the trusted-host flags pip
    # fails with CERTIFICATE_VERIFY_FAILED here.
    & $python -m pip install --disable-pip-version-check `
        --trusted-host pypi.org --trusted-host files.pythonhosted.org `
        --retries 5 --timeout 60 `
        -r (Join-Path $root 'requirements.txt')
    if ($Setup) { Write-Host 'Setup complete.' -ForegroundColor Green; return }
}

if (-not (Test-Path $python)) {
    throw "No interpreter at $python. Run: .\run.ps1 -Setup"
}

$code = 0
Push-Location $root
try {
    if ($Test) {
        & $python -m pytest
    } elseif ($Demo) {
        & $python main.py --demo
    } elseif ($Once) {
        & $python main.py --once
    } elseif ($Watch) {
        & $python main.py --watch
    } else {
        & $python main.py
    }
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}

# Exit outside the try/finally: calling exit from inside one makes PowerShell
# report 255 instead of the child process's real code.
exit $code
