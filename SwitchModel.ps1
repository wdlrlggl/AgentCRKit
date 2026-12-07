<#
.SYNOPSIS
  Guarded GPT / DeepSeek model switch through Magpie.
.DESCRIPTION
  Selects the Codex model for the local Magpie gateway and validates
  the config, and (with -Probe) verifies the real upstream route with one small
  paid call. Default mode is a preview that writes nothing; pass -Apply -Yes to
  change config.toml. -Probe requires explicit -Probe together with -Apply -Yes.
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
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) { Write-Error "Python 3 not found"; exit 2 }
$script = Join-Path $PSScriptRoot "core\model_switch.py"
$argsList = @($script, "--target", $Target, "--home", $CodexHome, "--provider", $Provider)
if ($Apply) { $argsList += "--apply" }
if ($Yes) { $argsList += "--yes" }
if ($Probe) { $argsList += "--probe" }
if ($DryRun) { $argsList += "--dry-run" }
if ($JsonOut) { $argsList += @("--json-out", $JsonOut) }
& $py.Source @argsList
exit $LASTEXITCODE
