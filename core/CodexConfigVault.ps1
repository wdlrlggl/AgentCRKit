# CodexConfigVault.ps1 — LKG backup + model catalog/config recovery
# Default: diagnosis only. -Repair previews. -Repair -Apply -Yes applies.
[CmdletBinding()]
param(
    [string]$CodexHome = (Join-Path $env:USERPROFILE ".codex"),
    [switch]$Diagnose,
    [switch]$CreateLkg,
    [switch]$Repair,
    [switch]$Apply,
    [switch]$Yes,
    [string]$Rollback = "",
    [switch]$AllowVersionMismatch,
    [double]$PrewriteDelay = 0,
    [string]$JsonOut = ""
)
$ErrorActionPreference = "Stop"
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) { Write-Error "Python 3 not found"; exit 2 }
$script = Join-Path $PSScriptRoot "config_repair_v2.py"
$argsList = @($script, "--home", $CodexHome)
if ($Diagnose) { $argsList += "--diagnose" }
if ($CreateLkg) { $argsList += "--create-lkg" }
if ($Repair) { $argsList += "--repair" }
if ($Apply) { $argsList += "--apply" }
if ($Yes) { $argsList += "--yes" }
if ($Rollback) { $argsList += @("--rollback", $Rollback) }
if ($AllowVersionMismatch) { $argsList += "--allow-version-mismatch" }
if ($PrewriteDelay -gt 0) { $argsList += @("--prewrite-delay", "$PrewriteDelay") }
if ($JsonOut) { $argsList += @("--json-out", $JsonOut) }
& $py.Source @argsList
exit $LASTEXITCODE
