# Build a clean, reproducible, self-contained NEXUS release zip.
#
# - Installs frontend dependencies from package-lock.json (npm ci) by default.
# - Rebuilds frontend/dist from scratch so stale hashed chunks cannot ship.
# - Copies only source, runtime requirements, docs, and the built frontend.
# - Excludes .venv, node_modules, __pycache__, .pytest_cache, .env,
#   databases, and backups.
# - Stamps every archive entry with the source commit time (or SOURCE_DATE_EPOCH)
#   and writes entries in ordinal order with forward slashes, so rebuilding the
#   same commit produces the same archive bytes.
# - Writes BUILD-INFO.json with version, commit, commit time, and dirty state.
# - Writes a companion .sha256 checksum file next to the zip.
# - Includes an empty backend/data directory for first-run state.
#
# Usage:
#   .\scripts\package-release.ps1
#   .\scripts\package-release.ps1 -OutputDirectory C:\Temp\nexus-release
#   .\scripts\package-release.ps1 -RequireTag -SkipInstall
#   .\scripts\package-release.ps1 -SourceDateEpoch 1790000000

[CmdletBinding()]
param(
    [string]$OutputDirectory = "",
    [switch]$SkipInstall,
    [switch]$RequireTag,
    [Nullable[long]]$SourceDateEpoch = $null
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$frontend = Join-Path $root "frontend"
$backend = Join-Path $root "backend"
$gitignoreEpoch = 315532800 # 1980-01-01T00:00:00Z, the ZIP format minimum.

if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $root "release"
}

function Invoke-Git {
    param([string[]]$GitArguments)
    $output = & git -C $root @GitArguments 2>$null
    if ($LASTEXITCODE -ne 0) {
        return $null
    }
    return ($output -join "`n").Trim()
}

$packageJson = Get-Content (Join-Path $frontend "package.json") -Raw | ConvertFrom-Json
$version = $packageJson.version

$metaText = Get-Content (Join-Path $backend "app\meta.py") -Raw
$metaMatch = [regex]::Match($metaText, 'APP_VERSION\s*=\s*"([^"]+)"')
if (-not $metaMatch.Success -or $metaMatch.Groups[1].Value -ne $version) {
    throw "frontend/package.json ($version) and backend/app/meta.py disagree."
}

$commit = Invoke-Git @("rev-parse", "HEAD")
if (-not $commit) { $commit = "unknown" }
$commitTime = Invoke-Git @("show", "-s", "--format=%ct", "HEAD")
$dirty = $false
if ($commit -ne "unknown") {
    $status = Invoke-Git @("status", "--porcelain", "--untracked-files=no")
    if ($status) { $dirty = $true }
}

if ($RequireTag) {
    if ($commit -eq "unknown") { throw "-RequireTag needs a git checkout." }
    $tag = Invoke-Git @("describe", "--tags", "--exact-match", "HEAD")
    if (-not $tag) { throw "HEAD is not tagged; tag v$version before packaging a release." }
    if ($tag -ne "v$version") {
        throw "Tag '$tag' does not match package version v$version."
    }
    if ($dirty) { throw "Refusing to package a tagged release from a dirty worktree." }
}

if ($null -ne $SourceDateEpoch) {
    $epoch = [long]$SourceDateEpoch
} elseif ($env:SOURCE_DATE_EPOCH) {
    $epoch = [long]$env:SOURCE_DATE_EPOCH
} elseif ($commitTime) {
    $epoch = [long]$commitTime
} else {
    $epoch = $gitignoreEpoch
}

if ($epoch -lt $gitignoreEpoch) { $epoch = [long]$gitignoreEpoch }

$stamp = [DateTimeOffset]::FromUnixTimeSeconds($epoch).ToUniversalTime()
$stampText = $stamp.ToString("yyyy-MM-ddTHH:mm:ssZ")

$stageRoot = Join-Path $env:TEMP ("nexus-release-" + [guid]::NewGuid().ToString("N"))
$stage = Join-Path $stageRoot "NEXUS"

function Copy-RequiredFile([string]$source, [string]$destination) {
    if (-not (Test-Path $source -PathType Leaf)) {
        throw "Missing required file: $source"
    }

    Copy-Item $source $destination -Force
}

function Write-Utf8NoBom([string]$path, [string]$content) {
    $encoding = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($path, $content, $encoding)
}

try {
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $stage "backend\data") -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $stage "frontend") -Force | Out-Null

    if (-not $SkipInstall) {
        Push-Location $frontend
        try {
            # npm writes progress/notices to stderr. With ErrorActionPreference=Stop
            # PowerShell turns that into a terminating error even when npm succeeds,
            # so relax it here and rely on exit codes instead.
            $npmErrorMode = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            $env:NPM_CONFIG_UPDATE_NOTIFIER = "false"

            try {
                npm ci
                if ($LASTEXITCODE -ne 0) { throw "npm ci failed." }
            } finally {
                $ErrorActionPreference = $npmErrorMode
            }
        } finally {
            Pop-Location
        }
    }

    Push-Location $frontend
    try {
        $npmErrorMode = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $env:NPM_CONFIG_UPDATE_NOTIFIER = "false"

        try {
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

    foreach ($name in @("README.md", "CHANGELOG.md", ".gitignore")) {
        Copy-RequiredFile (Join-Path $root $name) (Join-Path $stage $name)
    }

    $buildInfo = [ordered]@{
        name = "NEXUS"
        version = $version
        commit = $commit
        commit_time = $stampText
        source_date_epoch = $epoch
        dirty = $dirty
    }
    $buildInfoJson = ($buildInfo | ConvertTo-Json -Depth 3) + "`n"
    Write-Utf8NoBom (Join-Path $stage "BUILD-INFO.json") $buildInfoJson

    # Keep the directory in the archive even though its contents are runtime state.
    Write-Utf8NoBom (Join-Path $stage "backend\data\.gitkeep") ""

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

    $distFiles = @(Get-ChildItem (Join-Path $stage "frontend\dist\assets") -File)
    if ($distFiles.Count -eq 0) {
        throw "The frontend build produced no assets."
    }

    # Get-ChildItem can return long-form FullName values even when $env:TEMP
    # holds an 8.3 short name (for example C:\Users\RUNNER~1 on CI). Anchor the
    # relative paths on an enumerated file's Directory.FullName so the prefix
    # length always matches the paths being sliced.
    $infoFile = Get-ChildItem -LiteralPath $stage -File |
        Where-Object { $_.Name -eq "BUILD-INFO.json" } |
        Select-Object -First 1
    if (-not $infoFile) {
        throw "BUILD-INFO.json was not staged."
    }
    $stageCanonical = $infoFile.Directory.FullName.TrimEnd("\")

    $files = @(Get-ChildItem -LiteralPath $stage -Recurse -File)
    $relativePaths = [string[]]@($files | ForEach-Object {
        $full = $_.FullName
        if ($full.Length -le $stageCanonical.Length -or
            -not $full.StartsWith($stageCanonical, [System.StringComparison]::OrdinalIgnoreCase) -or
            $full[$stageCanonical.Length] -ne "\") {
            throw "Staged file is outside the staging directory: $full"
        }
        $full.Substring($stageCanonical.Length + 1).Replace("\", "/")
    })
    [Array]::Sort($relativePaths, [System.StringComparer]::Ordinal)
    $filesByRelative = @{}
    foreach ($file in $files) {
        $relative = $file.FullName.Substring($stageCanonical.Length + 1).Replace("\", "/")
        # Deterministic timestamps make the extracted tree and the zip byte-stable.
        $file.LastWriteTimeUtc = $stamp.UtcDateTime
        $filesByRelative[$relative] = $file
    }

    New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
    $zipName = "NEXUS-v{0}.zip" -f $version
    $zip = Join-Path $OutputDirectory $zipName
    $checksumPath = "$zip.sha256"
    foreach ($old in @($zip, $checksumPath)) {
        if (Test-Path $old) { Remove-Item $old -Force }
    }

    # Compress-Archive writes backslash separators, which extract as literal
    # filename characters on Linux and macOS. Build the archive explicitly with
    # forward slashes and fixed entry timestamps.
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
            foreach ($relative in $relativePaths) {
                $file = $filesByRelative[$relative]
                $entry = $archive.CreateEntry(
                    "NEXUS/$relative",
                    [System.IO.Compression.CompressionLevel]::Optimal
                )
                $entry.LastWriteTime = $stamp
                $entryStream = $entry.Open()

                try {
                    $fileStream = [System.IO.File]::OpenRead($file.FullName)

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

    $hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Utf8NoBom $checksumPath ("{0}  {1}`n" -f $hash, $zipName)

    Write-Host ("Created {0} ({1:N0} bytes, {2} files, {3} frontend assets)" -f $zip, (Get-Item $zip).Length, $relativePaths.Count, $distFiles.Count)
    Write-Host ("SHA256  {0}" -f $hash)
    Write-Host ("Wrote   {0}" -f $checksumPath)
} finally {
    Remove-Item $stageRoot -Recurse -Force -ErrorAction SilentlyContinue
}
