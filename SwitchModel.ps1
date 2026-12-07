<#
.SYNOPSIS
  Guarded GPT / DeepSeek model switch through Magpie.
.DESCRIPTION
  Selects the Codex model for the local Magpie gateway and validates the config.
  Default mode previews; pass -Apply -Yes to change config.toml.
  -Probe requires -Apply -Yes and currently returns BLOCKED before applying
  until upstream request and cost limits can be enforced.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Target,
    [ValidateSet("auto", "openai", "magpie")][string]$Provider = "auto",
    [switch]$Probe,
    [switch]$Apply,
    [switch]$Yes,
    [switch]$DryRun,
    [string]$CodexHome = $(if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE ".codex" }),
    [string]$JsonOut = ""
)
$ErrorActionPreference = "Stop"
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) { [Console]::Error.WriteLine("Python 3.11+ is required on PATH"); exit 3 }
$script = Join-Path $PSScriptRoot "core\model_switch.py"
$argsList = @($script, "--target", $Target, "--home", $CodexHome, "--provider", $Provider)
if ($Apply) { $argsList += "--apply" }
if ($Yes) { $argsList += "--yes" }
if ($Probe) { $argsList += "--probe" }
if ($DryRun) { $argsList += "--dry-run" }
if ($JsonOut) { $argsList += @("--json-out", $JsonOut) }
& $py.Source @argsList
exit $LASTEXITCODE
