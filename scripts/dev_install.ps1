# Symlinks (or copies, as a fallback) the plugin package into the current
# user's default QGIS profile so it shows up in the QGIS Plugin Manager for
# manual testing, without needing to zip/re-zip on every change.
#
# Usage (from a PowerShell prompt): .\scripts\dev_install.ps1

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Source = Join-Path $RepoRoot "spectral_library_manager"

# QGIS 4 keeps its profiles under QGIS4, QGIS 3 under QGIS3; prefer the newer one.
$ProfilesRoot = @("QGIS\QGIS4\profiles", "QGIS\QGIS3\profiles") |
    ForEach-Object { Join-Path $env:APPDATA $_ } |
    Where-Object { Test-Path $_ } |
    Select-Object -First 1
if (-not $ProfilesRoot) {
    throw "No QGIS 3 or QGIS 4 profiles folder found under '$env:APPDATA\QGIS'. Is QGIS installed for this user?"
}

$Profile = Get-Item (Join-Path $ProfilesRoot "default") -ErrorAction SilentlyContinue
if (-not $Profile) {
    $Profile = Get-ChildItem $ProfilesRoot -Directory | Select-Object -First 1
}
if (-not $Profile) {
    throw "No QGIS profile found under '$ProfilesRoot'."
}

$PluginsDir = Join-Path $Profile.FullName "python\plugins"
New-Item -ItemType Directory -Force -Path $PluginsDir | Out-Null

$Target = Join-Path $PluginsDir "spectral_library_manager"
if (Test-Path $Target) {
    Remove-Item $Target -Recurse -Force -Confirm:$false
}

try {
    New-Item -ItemType SymbolicLink -Path $Target -Target $Source | Out-Null
    Write-Host "Symlinked plugin into: $Target"
} catch {
    Write-Warning "Symlink failed (try running PowerShell as Administrator for symlinks). Copying instead."
    Copy-Item $Source $Target -Recurse -Force
    Write-Host "Copied plugin into: $Target"
}

Write-Host "Now (re)start QGIS and enable 'Speclib Studio' in the Plugin Manager."
