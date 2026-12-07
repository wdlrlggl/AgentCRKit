param(
  [string]$CodexHome = $(if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE ".codex" }),
  [switch]$Diagnose, [switch]$CreateLkg, [switch]$Repair, [switch]$Apply, [switch]$Yes,
  [string]$Rollback = "", [switch]$AllowVersionMismatch, [double]$PrewriteDelay = 0,
  [string]$JsonOut = ""
)
$script = Join-Path $PSScriptRoot "core\CodexConfigVault.ps1"
$forward = @{
  CodexHome = $CodexHome; Diagnose = $Diagnose; CreateLkg = $CreateLkg
  Repair = $Repair; Apply = $Apply; Yes = $Yes; Rollback = $Rollback
  AllowVersionMismatch = $AllowVersionMismatch; PrewriteDelay = $PrewriteDelay
}
if ($JsonOut) { $forward.JsonOut = $JsonOut }
& $script @forward
exit $LASTEXITCODE
