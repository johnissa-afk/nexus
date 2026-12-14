# Build a clean, self-contained NEXUS release zip.
#
# - Rebuilds frontend/dist from scratch so stale hashed chunks cannot ship.
# - Copies only source, runtime requirements, and the built frontend.
# - Excludes .venv, node_modules, __pycache__, .pytest_cache, .env,
#   databases, and backups.
# - Writes ZIP entries with forward slashes so the archive extracts correctly
#   on Windows, Linux, and macOS.
# - Includes an empty backend/data directory for first-run state.
#
# Usage:
#   .\scripts\package-release.ps1
#   .\scripts\package-release.ps1 -OutputDirectory C:\Temp\nexus-release

[CmdletBinding()]
param(
    [string]$OutputDirectory = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$frontend = Join-Path $root "frontend"
$backend = Join-Path $root "backend"

if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $root "release"
}

$packageJson = Get-Content (Join-Path $frontend "package.json") -Raw | ConvertFrom-Json
$version = $packageJson.version
$stageRoot = Join-Path $env:TEMP ("nexus-release-" + [guid]::NewGuid().ToString("N"))
$stage = Join-Path $stageRoot "NEXUS"

function Copy-RequiredFile([string]$source, [string]$destination) {
    if (-not (Test-Path $source -PathType Leaf)) {
        throw "Missing required file: $source"
    }

    Copy-Item $source $destination -Force
}

try {
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $stage "backend\data") -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $stage "frontend") -Force | Out-Null

    Push-Location $frontend
    try {
        # npm writes progress/notices to stderr. With ErrorActionPreference=Stop
        # PowerShell turns that into a terminating error even when npm succeeds,
        # so relax it here and rely on exit codes instead.
        $npmErrorMode = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $env:NPM_CONFIG_UPDATE_NOTIFIER = "false"

        try {
            if (-not (Test-Path (Join-Path $frontend "node_modules"))) {
                npm ci
                if ($LASTEXITCODE -ne 0) { throw "npm ci failed." }
            }

            if (Test-Path (Join-Path $frontend "dist")) {
                Remove-Item (Join-Path $frontend "dist") -Recurse -Force
            }

            npm run build
            if ($LASTEXITCODE -ne 0) { throw "npm run build failed." }
        } finally {
            $ErrorActionPreference = $npmErrorMode
        }
    } finally {
        Pop-Location
    }

    Copy-Item (Join-Path $backend "app") (Join-Path $stage "backend\app") -Recurse
    Copy-Item (Join-Path $backend "requirements.txt") (Join-Path $stage "backend\requirements.txt")
    Copy-RequiredFile (Join-Path $backend ".env.example") (Join-Path $stage "backend\.env.example")

    Copy-Item (Join-Path $frontend "src") (Join-Path $stage "frontend\src") -Recurse
    Copy-Item (Join-Path $frontend "dist") (Join-Path $stage "frontend\dist") -Recurse
    foreach ($name in @("index.html", "package.json", "package-lock.json", "vite.config.js")) {
        Copy-RequiredFile (Join-Path $frontend $name) (Join-Path $stage "frontend\$name")
    }

    Copy-RequiredFile (Join-Path $root "README.md") (Join-Path $stage "README.md")
    Copy-RequiredFile (Join-Path $root ".gitignore") (Join-Path $stage ".gitignore")

    # Keep the directory in the archive even though its contents are runtime state.
    Set-Content -Path (Join-Path $stage "backend\data\.gitkeep") -Value "" -NoNewline

    Get-ChildItem $stage -Recurse -Directory -Filter "__pycache__" |
        Remove-Item -Recurse -Force
    Get-ChildItem $stage -Recurse -Directory -Filter ".pytest_cache" |
        Remove-Item -Recurse -Force
    Get-ChildItem $stage -Recurse -File -Include "*.pyc", "*.pyo" |
        Remove-Item -Force

    $junk = Get-ChildItem $stage -Recurse -Force | Where-Object {
        $_.Name -in @(".env", ".venv", "node_modules", ".pytest_cache") -or
        $_.Name -like "*.db" -or
        $_.Name -like "*.db-wal" -or
        $_.Name -like "*.db-shm"
    }

    if ($junk) {
        throw "Refusing to package runtime or secret files: $($junk.FullName -join ', ')"
    }

    $distFiles = Get-ChildItem (Join-Path $stage "frontend\dist\assets") -File
    if ($distFiles.Count -eq 0) {
        throw "The frontend build produced no assets."
    }

    New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
    $zip = Join-Path $OutputDirectory ("NEXUS-v{0}.zip" -f $version)
    if (Test-Path $zip) { Remove-Item $zip -Force }

    # Compress-Archive writes backslash separators, which extract as literal
    # filename characters on Linux and macOS. Build the archive explicitly with
    # forward slashes to match the ZIP specification.
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem

    $zipStream = [System.IO.File]::Open(
        $zip, [System.IO.FileMode]::Create, [System.IO.FileAccess]::Write
    )

    try {
        $archive = [System.IO.Compression.ZipArchive]::new(
            $zipStream,
            [System.IO.Compression.ZipArchiveMode]::Create,
            $true
        )

        try {
            Get-ChildItem $stage -Recurse -File | ForEach-Object {
                $relative = "NEXUS/" +
                    $_.FullName.Substring($stage.Length + 1).Replace("\", "/")
                $entry = $archive.CreateEntry(
                    $relative,
                    [System.IO.Compression.CompressionLevel]::Optimal
                )
                $entryStream = $entry.Open()

                try {
                    $fileStream = [System.IO.File]::OpenRead($_.FullName)

                    try {
                        $fileStream.CopyTo($entryStream)
                    } finally {
                        $fileStream.Dispose()
                    }
                } finally {
                    $entryStream.Dispose()
                }
            }
        } finally {
            $archive.Dispose()
        }
    } finally {
        $zipStream.Dispose()
    }

    Write-Host ("Created {0} ({1:N0} bytes, {2} frontend assets)" -f $zip, (Get-Item $zip).Length, $distFiles.Count)
} finally {
    Remove-Item $stageRoot -Recurse -Force -ErrorAction SilentlyContinue
}
