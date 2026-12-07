param(
  [string]$CodexHome = (Join-Path $env:USERPROFILE ".codex"),
  [string]$ProviderId = "magpie",
  [switch]$Apply,
  [switch]$Yes,
  [string]$RollbackBackup = "",
  [string]$PreviewPath = "",
  [int]$WaitSeconds = 2
)
$script = Join-Path $PSScriptRoot "core\CodexCompatibilityRepair.ps1"
& $script -CodexHome $CodexHome -ProviderId $ProviderId -Apply:$Apply -Yes:$Yes `
  -RollbackBackup $RollbackBackup -PreviewPath $PreviewPath -WaitSeconds $WaitSeconds
exit $LASTEXITCODE
