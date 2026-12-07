param(
  [string]$CodexHome = (Join-Path $env:USERPROFILE ".codex"),
  [string]$ProviderId = "magpie",
  [switch]$Apply,
  [switch]$Yes,
  [string]$RollbackBackup = "",
  [string]$PreviewPath = "",
  [int]$WaitSeconds = 2
)
# --- AgentCRKit compatibility prelude -------------------------------------
# A PowerShell 7 module directory earlier on PSModulePath can shadow the
# Windows PowerShell 5.1 module that provides Get-FileHash. Load the 5.1 module
# only if the command is genuinely missing. This changes nothing global.
if (-not (Get-Command Get-FileHash -ErrorAction SilentlyContinue)) {
    $utility = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\Modules\Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1'
    if (Test-Path -LiteralPath $utility) {
        Import-Module -Name $utility -ErrorAction SilentlyContinue
    }
}
if (-not (Get-Command Get-FileHash -ErrorAction SilentlyContinue)) {
    [Console]::Error.WriteLine("AgentCRKit: Get-FileHash is unavailable. Run this script in Windows PowerShell 5.1 or PowerShell 7 with intact modules.")
    exit 3
}
# --- end compatibility prelude -------------------------------------------

$script = Join-Path $PSScriptRoot "core\CodexCompatibilityRepair.ps1"
& $script -CodexHome $CodexHome -ProviderId $ProviderId -Apply:$Apply -Yes:$Yes `
  -RollbackBackup $RollbackBackup -PreviewPath $PreviewPath -WaitSeconds $WaitSeconds
exit $LASTEXITCODE
