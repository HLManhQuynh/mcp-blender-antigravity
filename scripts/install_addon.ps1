param(
    [string]$BlenderVersion = "5.3"
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$AddonSource = Join-Path $ProjectRoot "addon\blender_mcp_addon.py"

if (-not (Test-Path $AddonSource)) {
    throw "Addon source file not found: $AddonSource"
}

$BlenderBase = Join-Path $env:APPDATA "Blender Foundation\Blender"
$TargetVersionDir = Join-Path $BlenderBase $BlenderVersion

if (-not (Test-Path $TargetVersionDir)) {
    $Available = Get-ChildItem -Path $BlenderBase -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending
    if ($Available.Count -gt 0) {
        $TargetVersionDir = $Available[0].FullName
        Write-Host "Version $BlenderVersion not found; falling back to $($Available[0].Name)" -ForegroundColor Yellow
    } else {
        New-Item -ItemType Directory -Path $TargetVersionDir -Force | Out-Null
    }
}

$AddonsDir = Join-Path $TargetVersionDir "scripts\addons"
New-Item -ItemType Directory -Path $AddonsDir -Force | Out-Null

$Destination = Join-Path $AddonsDir "blender_mcp_addon.py"
Copy-Item -Path $AddonSource -Destination $Destination -Force

Write-Host "Installed Antigravity Blender MCP Add-on to:" -ForegroundColor Green
Write-Host "  $Destination"
Write-Host ""
Write-Host "Next steps in Blender:" -ForegroundColor Cyan
Write-Host "  1. Open Blender -> Edit -> Preferences -> Add-ons"
Write-Host "  2. Search 'Antigravity Blender MCP' and check the box to enable it"
Write-Host "  3. In 3D Viewport, press N -> tab 'Antigravity MCP' -> click 'Start Server'"
