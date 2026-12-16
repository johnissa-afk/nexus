# Run NEXUS's local quality gate: backend lint/tests, frontend lint/tests/build.
#
# Usage (from the repository root):
#   .\scripts\check.ps1
#   .\scripts\check.ps1 -SkipTests
#   .\scripts\check.ps1 -SkipBuild -Python C:\Python312\python.exe

[CmdletBinding()]
param(
    [switch]$SkipTests,
    [switch]$SkipBuild,
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root "backend"
$frontend = Join-Path $root "frontend"

function Resolve-Python {
    if ($Python) {
        if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
            throw "Python executable not found: $Python"
        }
        return (Resolve-Path -LiteralPath $Python).Path
    }

    $venvCandidates = @(
        (Join-Path $backend ".venv\Scripts\python.exe"),
        (Join-Path $backend ".venv/bin/python")
    )
    foreach ($candidate in $venvCandidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }

    $command = Get-Command python -ErrorAction SilentlyContinue
    if ($command) {
        return $command.Source
    }

    throw "Python was not found. Create backend\.venv or pass -Python <path>."
}

function Invoke-NativeStep {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$Directory,
        [Parameter(Mandatory = $true)][string]$Executable,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )

    Write-Host ""
    Write-Host "==> $Name" -ForegroundColor Cyan

    Push-Location -LiteralPath $Directory
    try {
        & $Executable @Arguments
        $exitCode = $LASTEXITCODE
    } finally {
        Pop-Location
    }

    if ($exitCode -ne 0) {
        throw "$Name failed (exit code $exitCode)."
    }
}

$pythonPath = Resolve-Python

if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    throw "npm was not found. Install Node.js 20 LTS or newer."
}
if (-not (Test-Path -LiteralPath (Join-Path $frontend "node_modules") -PathType Container)) {
    throw "Frontend dependencies are missing. Run 'npm ci' in frontend first."
}

Write-Host "NEXUS checks" -ForegroundColor Green
Write-Host "  root:   $root"
Write-Host "  python: $pythonPath"

Invoke-NativeStep "Backend lint (ruff)" $backend $pythonPath @("-m", "ruff", "check", ".")
Invoke-NativeStep "Frontend lint (eslint)" $frontend "npm" @("run", "lint")

if (-not $SkipTests) {
    Invoke-NativeStep "Backend tests (pytest)" $backend $pythonPath @("-m", "pytest")
    Invoke-NativeStep "Frontend tests (vitest)" $frontend "npm" @("test")
}

if (-not $SkipBuild) {
    Invoke-NativeStep "Frontend build (vite)" $frontend "npm" @("run", "build")
}

Write-Host ""
Write-Host "All checks passed." -ForegroundColor Green
