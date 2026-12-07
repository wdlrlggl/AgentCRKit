<#
.SYNOPSIS
  Guarded GPT / DeepSeek model switch through Magpie.
.DESCRIPTION
  Switches through Magpie, restores model_catalog_json/model_provider, validates
  the config, and (with -Probe) verifies the real upstream route with one small
  paid call. Default mode is a preview that writes nothing; pass -Apply -Yes to
  change config.toml. -Probe needs its own -Probe -Yes consent.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Target,
    [ValidateSet("auto", "openai", "magpie")][string]$Provider = "auto",
    [switch]$Probe,
    [switch]$Apply,
    [switch]$Yes,
    [switch]$DryRun,
    [string]$CodexHome = (Join-Path $env:USERPROFILE ".codex"),
    [string]$JsonOut = ""
)
$ErrorActionPreference = "Stop"
if ($Probe -and -not $Yes) { Write-Error "-Probe makes a paid call and requires -Probe -Yes"; exit 2 }
if ($Apply -and -not $Yes) { Write-Error "-Apply changes config.toml and requires -Yes"; exit 2 }
if (-not $Apply -and -not $DryRun) { $DryRun = $true }
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) { Write-Error "Python 3 not found"; exit 2 }
$script = Join-Path $PSScriptRoot "core\model_switch.py"
$argsList = @($script, "--target", $Target, "--home", $CodexHome, "--provider", $Provider)
if ($Probe) { $argsList += "--probe" }
if ($DryRun) { $argsList += "--dry-run" }
if ($JsonOut) { $argsList += @("--json-out", $JsonOut) }
& $py.Source @argsList
exit $LASTEXITCODE
