param(
  [Parameter(Mandatory=$true)][string]$Session,
  [string]$Project = "",
  [Parameter(Mandatory=$true)][string]$Out,
  [switch]$AuthorizeThirdParty
)
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) { [Console]::Error.WriteLine("Python 3.11+ not found on PATH"); [Environment]::Exit(3) }
if ((Test-Path -LiteralPath $Out) -and @(Get-ChildItem -LiteralPath $Out -Force).Count -gt 0) {
    [Console]::Error.WriteLine("Output folder is not empty: $Out. Choose a new folder; refusing to overwrite.")
    [Environment]::Exit(2)
}
Write-Warning "Redaction is pattern-based and not a guarantee. Review every handoff before sharing it."
$argsList = @((Join-Path $PSScriptRoot "core\build_handoff.py"), "--session", $Session, "--out", $Out)
if ($Project) { $argsList += @("--project", $Project) }
if ($AuthorizeThirdParty) { $argsList += @("--authorize-third-party", "--third-party-basis", "explicit user authorization") }
& $py.Source @argsList
exit $LASTEXITCODE
