param(
  [string]$CodexHome = $(if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE ".codex" }),
  [string]$OutputPath = "",
  [int]$MaxHistoryFiles = 30,
  [switch]$NoReport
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

$script = Join-Path $PSScriptRoot "core\CodexHealthCheck.ps1"
$forward = @{ CodexHome = $CodexHome; MaxHistoryFiles = $MaxHistoryFiles; NoReport = $NoReport }
if ($OutputPath) { $forward.OutputPath = $OutputPath }
& $script @forward
exit $LASTEXITCODE
