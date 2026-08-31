<#
.SYNOPSIS
    Builds the Agent Observer Windows installer and portable ZIP.

.DESCRIPTION
    icon -> PyInstaller -> self-test -> Inno Setup -> portable ZIP.
    Artifacts land in dist\installer\.

    Build work happens on a LOCAL scratch directory by default. This project
    normally lives on a redirected network drive, where writing ~140 MB of Qt
    binaries takes minutes; only the finished bundle is copied back.

    The self-test step is not optional decoration. A frozen Qt app fails at
    *runtime*: one missing hidden import or one over-eager exclude produces an
    installer that builds cleanly and then dies on launch. The gate runs the
    built executable and refuses to package it unless it starts, polls, builds
    both chart tabs and shuts down cleanly.

.PARAMETER Python
    Build interpreter. Needs pyinstaller + pillow, and the app's own runtime
    dependencies. Create it once with -Setup.

.PARAMETER Setup
    Create/refresh the build venv, then exit.

.PARAMETER SkipIcon
    Reuse the existing assets\app.ico instead of regenerating it.

.PARAMETER SkipInstaller
    Build the bundle and stop -- useful when iterating without Inno Setup.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Setup
    powershell -ExecutionPolicy Bypass -File packaging\build.ps1
#>
[CmdletBinding()]
param(
    [string]$Python  = "$env:LOCALAPPDATA\AgentObserver\buildvenv\Scripts\python.exe",
    [string]$Iscc    = "$env:LOCALAPPDATA\InnoSetup6\ISCC.exe",
    [string]$WorkRoot = "$env:LOCALAPPDATA\AgentObserver\build",
    [switch]$Setup,
    [switch]$SkipIcon,
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

Write-Host "== Agent Observer build ==" -ForegroundColor Cyan
Write-Host "project : $root"
Write-Host "python  : $Python"

# --- 0. build venv ---------------------------------------------------------
if ($Setup) {
    Write-Host "`n[setup] creating build venv..." -ForegroundColor Cyan
    $venvDir = Split-Path -Parent (Split-Path -Parent $Python)
    if (-not (Test-Path $Python)) {
        & py -3 -m venv $venvDir
        if (-not (Test-Path $Python)) { & python -m venv $venvDir }
    }
    # This network intercepts TLS to PyPI; without the trusted-host flags pip
    # fails with CERTIFICATE_VERIFY_FAILED here.
    & $Python -m pip install --disable-pip-version-check `
        --trusted-host pypi.org --trusted-host files.pythonhosted.org `
        --retries 5 --timeout 60 `
        pyinstaller pillow PySide6-Essentials pyqtgraph numpy psutil
    if ($LASTEXITCODE -ne 0) { throw "build venv setup failed" }
    Write-Host "[setup] done. Re-run without -Setup to build." -ForegroundColor Green
    return
}

if (-not (Test-Path $Python)) {
    throw "Build interpreter not found: $Python`n" +
          "Run: powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Setup"
}

# --- version: one source of truth -----------------------------------------
$verLine = Select-String -Path "observer\version.py" -Pattern '__version__\s*=\s*"([^"]+)"'
if (-not $verLine) { throw "could not read __version__ from observer\version.py" }
$appVersion = $verLine.Matches[0].Groups[1].Value
Write-Host "version : $appVersion (from observer\version.py)"

# PyInstaller reads version_info.txt directly, so the version cannot be
# injected -- verify instead of shipping mismatched file metadata.
$viExpect = ($appVersion -split '\.')[0..2] -join ', '
$vi = Get-Content "packaging\version_info.txt" -Raw
if ($vi -notmatch [regex]::Escape("filevers=($viExpect, 0)")) {
    throw ("packaging\version_info.txt does not match version $appVersion " +
           "-- expected 'filevers=($viExpect, 0)'. Update it and rebuild.")
}
if ($vi -notmatch [regex]::Escape("'$appVersion.0'")) {
    throw ("packaging\version_info.txt File/ProductVersion does not match " +
           "$appVersion.0. Update it and rebuild.")
}

# --- 1. icon ---------------------------------------------------------------
if ($SkipIcon) {
    Write-Host "`n[1/5] icon: skipped (reusing assets\app.ico)" -ForegroundColor Cyan
} else {
    Write-Host "`n[1/5] generating icon..." -ForegroundColor Cyan
    & $Python packaging\make_icon.py
    if ($LASTEXITCODE -ne 0) { throw "icon generation failed" }
}
if (-not (Test-Path "assets\app.ico")) { throw "assets\app.ico is missing" }

# --- 2. PyInstaller --------------------------------------------------------
Write-Host "`n[2/5] building executables (PyInstaller)..." -ForegroundColor Cyan
$distDir = Join-Path $root "dist"
$work  = Join-Path $WorkRoot "work"
$stage = Join-Path $WorkRoot "dist"
New-Item -ItemType Directory -Force $work, $stage, $distDir | Out-Null

& $Python -m PyInstaller packaging\agent_observer.spec --noconfirm `
    --distpath $stage --workpath $work
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$bundle = Join-Path $stage "AgentObserver"
$exe    = Join-Path $bundle "AgentObserver.exe"
$cliExe = Join-Path $bundle "agent-observer-cli.exe"
foreach ($f in @($exe, $cliExe)) {
    if (-not (Test-Path $f)) { throw "expected executable missing: $f" }
}
$size = [math]::Round(((Get-ChildItem $bundle -Recurse -File |
        Measure-Object Length -Sum).Sum / 1MB), 1)
Write-Host "      bundle: $size MB" -ForegroundColor Green

# --- 3. self-test the frozen build ----------------------------------------
Write-Host "`n[3/5] self-testing the built executable..." -ForegroundColor Cyan
# Redirect through Start-Process rather than `2>&1`. Piping a native exe's
# stderr inside PowerShell wraps every line in an ErrorRecord and trips
# $ErrorActionPreference = Stop even when the process exited 0 -- and Qt writes
# a harmless font-directory notice to stderr under the offscreen platform.
$soFile = Join-Path $env:TEMP "agent-observer-selftest.out"
$seFile = Join-Path $env:TEMP "agent-observer-selftest.err"
$proc = Start-Process -FilePath $cliExe -ArgumentList "--selftest" `
    -NoNewWindow -Wait -PassThru `
    -RedirectStandardOutput $soFile -RedirectStandardError $seFile
$selftest = @(Get-Content $soFile -ErrorAction SilentlyContinue)
$selftest | ForEach-Object { Write-Host "      $_" }
$stderrText = (Get-Content $seFile -Raw -ErrorAction SilentlyContinue)
if ($proc.ExitCode -ne 0 -or ($selftest -join "`n") -notmatch "SELFTEST PASS") {
    if ($stderrText) { Write-Host "      stderr: $stderrText" -ForegroundColor Yellow }
    throw ("the frozen build failed its self-test (exit $($proc.ExitCode)) -- " +
           "not packaging it. A missing hidden import or an over-eager exclude " +
           "in packaging\agent_observer.spec is the usual cause.")
}
Remove-Item $soFile, $seFile -Force -ErrorAction SilentlyContinue
Write-Host "      self-test passed" -ForegroundColor Green

# Inno Setup reads from dist\AgentObserver relative to the project.
$localBundle = Join-Path $distDir "AgentObserver"
if ($bundle -ne $localBundle) {
    Write-Host "      copying bundle into project dist\ ..."
    if (Test-Path $localBundle) {
        Remove-Item $localBundle -Recurse -Force -Confirm:$false
    }
    Copy-Item $bundle $localBundle -Recurse -Force
}

# --- 4. installer ----------------------------------------------------------
$outDir = Join-Path $distDir "installer"
New-Item -ItemType Directory -Force $outDir | Out-Null

if ($SkipInstaller) {
    Write-Host "`n[4/5] installer: skipped (-SkipInstaller)" -ForegroundColor Yellow
} else {
    Write-Host "`n[4/5] building installer (Inno Setup)..." -ForegroundColor Cyan
    if (-not (Test-Path $Iscc)) {
        throw "ISCC.exe not found: $Iscc  (install Inno Setup 6)"
    }
    # Drop installers from earlier versions so the output folder never offers
    # two versions side by side.
    Get-ChildItem $outDir -Filter "*-setup.exe" -ErrorAction SilentlyContinue |
        Remove-Item -Force -Confirm:$false -ErrorAction SilentlyContinue

    & $Iscc /Q "/DAppVersion=$appVersion" "packaging\installer.iss"
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
}

# --- 5. portable zip -------------------------------------------------------
Write-Host "`n[5/5] packing portable ZIP..." -ForegroundColor Cyan
$zip = Join-Path $outDir "AgentObserver-$appVersion-portable.zip"
if (Test-Path $zip) { Remove-Item $zip -Force -Confirm:$false }
Compress-Archive -Path $localBundle -DestinationPath $zip -CompressionLevel Optimal

Write-Host "`n== done ==" -ForegroundColor Green
Get-ChildItem $outDir | Sort-Object Name | ForEach-Object {
    Write-Host ("  {0}  ({1} MB)" -f $_.Name, [math]::Round($_.Length / 1MB, 1))
}
