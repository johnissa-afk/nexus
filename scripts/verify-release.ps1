# Verify a built NEXUS release zip before it is published.
#
# Checks:
# - SHA256 matches the companion .sha256 file (when present).
# - Required files exist and no secrets, databases, or dependency folders ship.
# - Entry names use forward slashes and all carry the same fixed timestamp.
# - Versions in frontend/package.json, backend/app/meta.py, and BUILD-INFO.json
#   agree, and BUILD-INFO.json is valid JSON.
#
# Usage:
#   .\scripts\verify-release.ps1 -ZipPath .\release\NEXUS-v0.13.0.zip

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$ZipPath
)

$ErrorActionPreference = "Stop"
$zip = (Resolve-Path -LiteralPath $ZipPath).Path
$checksumPath = "$zip.sha256"

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$actualHash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
if (Test-Path -LiteralPath $checksumPath) {
    $expected = ((Get-Content -LiteralPath $checksumPath -Raw).Trim() -split "\s+")[0].ToLowerInvariant()
    if ($expected -ne $actualHash) {
        throw "Checksum mismatch: file is $actualHash, $checksumPath says $expected."
    }
    Write-Host "Checksum OK  $actualHash"
} else {
    Write-Host "Checksum     no .sha256 file found; computed $actualHash"
}

$archive = [System.IO.Compression.ZipFile]::OpenRead($zip)
try {
    $entries = @($archive.Entries | Where-Object { $_.FullName -notlike "*/" })
    $names = @{}
    $timestamps = @{}

    foreach ($entry in $entries) {
        $name = $entry.FullName
        if ($name.Contains("\")) {
            throw "Archive entry uses a backslash: $name"
        }
        if (-not $name.StartsWith("NEXUS/")) {
            throw "Archive entry is outside the NEXUS folder: $name"
        }
        $names[$name] = $entry
        $timestamps[$entry.LastWriteTime.UtcDateTime.ToString("yyyy-MM-ddTHH:mm:ssZ")] = $true
    }

    if ($timestamps.Count -ne 1) {
        throw "Archive entries have $($timestamps.Count) different timestamps; expected one fixed timestamp."
    }

    $required = @(
        "NEXUS/BUILD-INFO.json",
        "NEXUS/README.md",
        "NEXUS/CHANGELOG.md",
        "NEXUS/backend/app/main.py",
        "NEXUS/backend/requirements.txt",
        "NEXUS/backend/.env.example",
        "NEXUS/backend/data/.gitkeep",
        "NEXUS/frontend/index.html",
        "NEXUS/frontend/package.json",
        "NEXUS/frontend/package-lock.json",
        "NEXUS/frontend/dist/index.html"
    )

    foreach ($name in $required) {
        if (-not $names.ContainsKey($name)) {
            throw "Missing required entry: $name"
        }
    }

    $forbidden = $entries | Where-Object {
        $leaf = $_.FullName.Split("/")[-1]
        $leaf -in @(".env", ".venv", "node_modules", "__pycache__", ".pytest_cache") -or
        $leaf -like "*.db" -or
        $leaf -like "*.db-wal" -or
        $leaf -like "*.db-shm" -or
        $leaf -like "*.pyc"
    }

    if ($forbidden) {
        throw "Forbidden runtime or secret entries found: $(($forbidden | ForEach-Object { $_.FullName }) -join ', ')"
    }

    $assets = $entries | Where-Object { $_.FullName -like "NEXUS/frontend/dist/assets/*" }
    if (-not $assets) {
        throw "The archive has no built frontend assets."
    }

    function Read-EntryText([string]$name) {
        $stream = $names[$name].Open()
        try {
            $reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::UTF8)
            try { return $reader.ReadToEnd() } finally { $reader.Dispose() }
        } finally {
            $stream.Dispose()
        }
    }

    $buildInfo = (Read-EntryText "NEXUS/BUILD-INFO.json") | ConvertFrom-Json
    $package = (Read-EntryText "NEXUS/frontend/package.json") | ConvertFrom-Json
    $metaText = Read-EntryText "NEXUS/backend/app/meta.py"
    $metaMatch = [regex]::Match($metaText, 'APP_VERSION\s*=\s*"([^"]+)"')

    if (-not $metaMatch.Success) { throw "APP_VERSION is missing from backend/app/meta.py." }
    $versions = @($buildInfo.version, $package.version, $metaMatch.Groups[1].Value)
    if (@($versions | Select-Object -Unique).Count -ne 1) {
        throw "Version mismatch: BUILD-INFO=$($buildInfo.version), package.json=$($package.version), meta.py=$($metaMatch.Groups[1].Value)."
    }

    $changelog = Read-EntryText "NEXUS/CHANGELOG.md"
    if ($changelog -notmatch [regex]::Escape("## [$($package.version)]") -and
        $changelog -notmatch [regex]::Escape("## v$($package.version)")) {
        throw "CHANGELOG.md has no entry for $($package.version)."
    }

    Write-Host ("Verified {0}: version {1}, {2} files, {3} assets, timestamp {4}" -f `
        (Split-Path -Leaf $zip), $package.version, $entries.Count, @($assets).Count, `
        ($timestamps.Keys | Select-Object -First 1))
} finally {
    $archive.Dispose()
}
