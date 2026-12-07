param([Parameter(ValueFromRemainingArguments=$true)][string[]]$Rest)
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) { [Console]::Error.WriteLine("Python 3.11+ not found on PATH"); [Environment]::Exit(3) }
& $py.Source (Join-Path $PSScriptRoot "core\contextkeeper.py") @Rest
exit $LASTEXITCODE
