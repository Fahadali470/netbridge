# Sets up the desktop development environment on Windows 10/11 (PowerShell). Requires Python 3.11+ from python.org.
# Usage: scripts\setup_windows.ps1 [-NoChecks]
param([switch]$NoChecks)
$ErrorActionPreference = "Stop"

Set-Location (Join-Path $PSScriptRoot "..\desktop")

$py = "python"
$pyArgs = @()
if (Get-Command "py" -ErrorAction SilentlyContinue) {
    $py = "py"
    $pyArgs = @("-3")
}
& $py @pyArgs --version
if ($LASTEXITCODE -ne 0) { Write-Error "Python 3.11 or newer is required."; exit 1 }
& $py @pyArgs -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)"
if ($LASTEXITCODE -ne 0) { Write-Error "Python 3.11 or newer is required."; exit 1 }

if (-not (Test-Path ".venv")) { & $py @pyArgs -m venv .venv; if ($LASTEXITCODE -ne 0) { exit 1 } }
$venvPy = Join-Path (Get-Location) ".venv\Scripts\python.exe"
& $venvPy -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { exit 1 }
& $venvPy -m pip install -e ".[dev]"
if ($LASTEXITCODE -ne 0) { exit 1 }

if (-not $NoChecks) {
    $env:QT_QPA_PLATFORM = "offscreen"
    Write-Host "== ruff =="; & $venvPy -m ruff check .; if ($LASTEXITCODE -ne 0) { exit 1 }
    & $venvPy -m ruff format --check .; if ($LASTEXITCODE -ne 0) { exit 1 }
    Write-Host "== mypy ==";  & $venvPy -m mypy; if ($LASTEXITCODE -ne 0) { exit 1 }
    Write-Host "== pytest =="; & $venvPy -m pytest -q; if ($LASTEXITCODE -ne 0) { exit 1 }
    Remove-Item Env:QT_QPA_PLATFORM
    Write-Host "== window smoke test =="
    $env:QT_QPA_PLATFORM = "offscreen"; & $venvPy -m netbridge --smoke-test; Remove-Item Env:QT_QPA_PLATFORM
}
Write-Host "Done. Activate with: desktop\.venv\Scripts\Activate.ps1"
