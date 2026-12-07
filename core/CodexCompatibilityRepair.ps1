<#
.SYNOPSIS
  Preview/apply/rollback the Codex third-party provider compaction compatibility fix.
.DESCRIPTION
  Default mode is preview only: no file is modified. -Apply -Yes performs the
  change after backing up config.toml and validating the proposed config with
  the installed Codex. It never touches auth, sessions, state databases,
  environment variables, or the built-in openai provider.
.PARAMETER CodexHome
  CODEX_HOME to repair. Defaults to CODEX_HOME, then $env:USERPROFILE\.codex.
.PARAMETER ProviderId
  Existing custom provider to use for third-party models. Defaults to magpie.
.PARAMETER Apply
  Apply the previewed change. Requires -Yes.
.PARAMETER Yes
  Confirms -Apply.
.PARAMETER RollbackBackup
  Restore from a verified compatibility backup directory. Requires -Yes.
.PARAMETER PreviewPath
  Optional path to create a JSON preview report.
.PARAMETER WaitSeconds
  Wait after apply before checking whether a manager (magpie) rewrote the file.
#>
[CmdletBinding()]

param(
    [string]$CodexHome = $(if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE ".codex" }),
    [string]$ProviderId = "magpie",
    [switch]$Apply,
    [switch]$Yes,
    [string]$RollbackBackup = "",
    [string]$PreviewPath = "",
    [int]$WaitSeconds = 2
)

$ErrorActionPreference = "Stop"
if (($Apply -or $RollbackBackup) -and -not $Yes) {
    [Console]::Error.WriteLine("Apply and rollback require -Yes")
    exit 2
}
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) { [Console]::Error.WriteLine("Python 3.11+ is required"); exit 3 }
$engine = Join-Path $PSScriptRoot "config_repair_v2.py"
$engineArgs = @($engine, "--home", $CodexHome, "--compatibility-provider", $ProviderId,
                "--compatibility-wait", "$WaitSeconds")
if ($Apply) { $engineArgs += "--apply" }
if ($Yes) { $engineArgs += "--yes" }
if ($RollbackBackup) { $engineArgs += @("--compatibility-backup", $RollbackBackup) }
if ($PreviewPath) { $engineArgs += @("--json-out", $PreviewPath) }
& $py.Source @engineArgs
exit $LASTEXITCODE
