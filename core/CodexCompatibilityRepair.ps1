<#
.SYNOPSIS
  Preview/apply/rollback the Codex third-party provider compaction compatibility fix.
.DESCRIPTION
  Default mode is preview only: no file is modified. -Apply -Yes performs the
  change after backing up config.toml and validating the proposed config with
  the installed Codex. It never touches auth, sessions, state databases,
  environment variables, or the built-in openai provider.
.PARAMETER CodexHome
  CODEX_HOME to repair. Defaults to $env:USERPROFILE\.codex.
.PARAMETER ProviderId
  Existing custom provider to use for third-party models. Defaults to magpie.
.PARAMETER Apply
  Apply the previewed change. Requires -Yes.
.PARAMETER Yes
  Confirms -Apply.
.PARAMETER RollbackBackup
  Restore config.toml from this backup and exit.
.PARAMETER PreviewPath
  Optional path to write the preview diff.
.PARAMETER WaitSeconds
  Wait after apply before checking whether a manager (magpie) rewrote the file.
#>
[CmdletBinding()]

param(
    [string]$CodexHome = (Join-Path $env:USERPROFILE ".codex"),
    [string]$ProviderId = "magpie",
    [switch]$Apply,
    [switch]$Yes,
    [string]$RollbackBackup = "",
    [string]$PreviewPath = "",
    [int]$WaitSeconds = 2
)

$ErrorActionPreference = "Stop"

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
$configPath = Join-Path $CodexHome "config.toml"
$report = [ordered]@{
    tool = "CodexCompatibilityRepair"
    version = 1
    generatedAt = (Get-Date).ToUniversalTime().ToString("o")
    codexHome = $CodexHome
    providerId = $ProviderId
    mode = if ($Apply) { "apply" } elseif ($RollbackBackup) { "rollback" } else { "preview" }
    changes = @()
    backup = $null
    rollback = $null
    validation = $null
    postCheck = $null
}

function Fail([string]$Message) {
    Write-Error $Message
    exit 2
}

function Get-CodexPath {
    $where = @(& where.exe codex 2>$null)
    foreach ($candidate in $where) {
        if ($candidate -match '\.(exe|cmd|bat)$') { return $candidate }
    }
    $cmd = Get-Command codex -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

function Invoke-Codex {
    param([string[]]$Arguments)
    $path = Get-CodexPath
    if (-not $path) { return @{ ExitCode = -1; StdOut = ""; StdErr = "codex not found" } }
    $oldEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $out = & $path @Arguments 2>$null
        $code = $LASTEXITCODE
        if ($null -eq $code) { $code = 0 }
        return @{ ExitCode = $code; StdOut = (($out | Out-String).Trim()); StdErr = "" }
    } catch {
        return @{ ExitCode = -1; StdOut = ""; StdErr = $_.Exception.Message }
    } finally {
        $ErrorActionPreference = $oldEap
    }
}

function Read-ConfigLines {
    param([string]$Path)
    $raw = [System.IO.File]::ReadAllText($Path)
    $eol = if ($raw.Contains("`r`n")) { "`r`n" } else { "`n" }
    $lines = $raw -split "`r?`n"
    if ($lines.Count -gt 0 -and $lines[$lines.Count - 1] -eq "") {
        $lines = $lines[0..($lines.Count - 2)]
    }
    return @{ Lines = $lines; Eol = $eol; Raw = $raw }
}

function Find-Provider {
    param([string[]]$Lines, [string]$Id)
    $section = $false
    $hasBase = $false
    $capValue = $null
    $capSection = -1
    for ($i = 0; $i -lt $Lines.Count; $i++) {
        $line = $Lines[$i]
        if ($line -match ('^\s*\[model_providers\.' + [regex]::Escape($Id) + '\]\s*$')) {
            $section = $true; continue
        }
        if ($line -match ('^\s*\[model_providers\.' + [regex]::Escape($Id) + '\.capabilities\]\s*$')) {
            $capSection = $i; continue
        }
        if ($line -match '^\s*\[') { $section = $false }
        if ($section -and $line -match '^\s*base_url\s*=') { $hasBase = $true }
        if ($capSection -ge 0 -and $i -gt $capSection -and $line -match '^\s*remote_compaction\s*=\s*"([^"]*)"') {
            $capValue = $Matches[1]
        }
    }
    return @{ Exists = ($capSection -ge 0 -or $section); HasBaseUrl = $hasBase; Capability = $capValue; CapSection = $capSection }
}

function Build-ProposedConfig {
    param([string[]]$Lines, [string]$Id)
    $out = New-Object System.Collections.ArrayList
    foreach ($l in $Lines) { [void]$out.Add($l) }

    # 1. model_provider: replace the first top-level assignment, else insert
    #    directly after the top-level model assignment.
    $found = $false
    $modelIndex = -1
    for ($i = 0; $i -lt $out.Count; $i++) {
        if ($out[$i] -match '^\s*model_provider\s*=') {
            $out[$i] = 'model_provider = "' + $Id + '"'
            $found = $true
            break
        }
        if ($out[$i] -match '^\s*model\s*=') { $modelIndex = $i }
    }
    if (-not $found) {
        if ($modelIndex -ge 0) { $out.Insert($modelIndex + 1, 'model_provider = "' + $Id + '"') }
        else { $out.Insert(0, 'model_provider = "' + $Id + '"') }
    }

    # 2. remote_compaction = "unsupported" under the provider capabilities.
    $info = Find-Provider $out $Id
    if (-not $info.Exists) { Fail "provider '$Id' not found; refusing to invent it" }
    if ($info.CapSection -ge 0) {
        $replaced = $false
        for ($i = $info.CapSection + 1; $i -lt $out.Count; $i++) {
            if ($out[$i] -match '^\s*\[') { break }
            if ($out[$i] -match '^\s*remote_compaction\s*=') {
                $out[$i] = 'remote_compaction = "unsupported"'
                $replaced = $true
                break
            }
        }
        if (-not $replaced) { $out.Insert($info.CapSection + 1, 'remote_compaction = "unsupported"') }
    } else {
        [void]$out.Add('')
        [void]$out.Add('[model_providers.' + $Id + '.capabilities]')
        [void]$out.Add('remote_compaction = "unsupported"')
    }
    return $out.ToArray()
}

function Show-Diff {
    param([string[]]$Before, [string[]]$After)
    $diff = Compare-Object -ReferenceObject $Before -DifferenceObject $After -SyncWindow 5
    $text = New-Object System.Collections.ArrayList
    foreach ($d in $diff) {
        if ($d.SideIndicator -eq "<=") { [void]$text.Add("- " + $d.InputObject) }
        elseif ($d.SideIndicator -eq "=>") { [void]$text.Add("+ " + $d.InputObject) }
        else { [void]$text.Add("  " + $d.InputObject) }
    }
    return ($text -join [Environment]::NewLine)
}

function Test-ProposedConfig {
    param([string[]]$Lines, [string]$Id)
    $temp = Join-Path $env:TEMP ("codex-repair-validate-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $temp -Force | Out-Null
    try {
        $text = ($Lines -join "`r`n") + "`r`n"
        [System.IO.File]::WriteAllText((Join-Path $temp "config.toml"), $text, (New-Object System.Text.UTF8Encoding($false)))
        foreach ($name in @("magpie-desktop-models.json", "models_cache.json", "models_cache.codex_work_desktop.json")) {
            $src = Join-Path $CodexHome $name
            if (Test-Path -LiteralPath $src) { Copy-Item -LiteralPath $src -Destination (Join-Path $temp $name) -Force }
        }
        $old = $env:CODEX_HOME
        try {
            $env:CODEX_HOME = $temp
            $run = Invoke-Codex @("doctor", "--json")
        } finally {
            if ($null -eq $old) { Remove-Item Env:CODEX_HOME -ErrorAction SilentlyContinue } else { $env:CODEX_HOME = $old }
        }
        if ($run.ExitCode -gt 1 -or -not $run.StdOut.Trim().StartsWith("{")) {
            return @{ ok = $false; reason = "doctor could not parse proposed config"; exit = $run.ExitCode; stderr = $run.StdErr; stdoutHead = $run.StdOut.Substring(0, [Math]::Min(200, $run.StdOut.Length)) }
        }
        $doc = $run.StdOut | ConvertFrom-Json
        $parse = $doc.checks."config.load".details."config.toml parse"
        $provider = $doc.checks."config.load".details."model provider"
        return @{ ok = ($parse -eq "ok"); parse = $parse; provider = $provider }
    } finally {
        Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue
    }
}

if ($RollbackBackup) {
    if (-not (Test-Path -LiteralPath $RollbackBackup)) { Fail "backup not found: $RollbackBackup" }
    $backupHash = (Get-FileHash -LiteralPath $RollbackBackup -Algorithm SHA256).Hash
    $currentHash = if (Test-Path -LiteralPath $configPath) { (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash } else { $null }
    $safety = Join-Path $CodexHome ("config.toml.bak-prerollback-" + (Get-Date -Format "yyyyMMdd-HHmmss") + "-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
    if (Test-Path -LiteralPath $configPath) {
        Copy-Item -LiteralPath $configPath -Destination $safety -Force
        $safetyHash = (Get-FileHash -LiteralPath $safety -Algorithm SHA256).Hash
        if ($safetyHash -ne $currentHash) { Fail "safety copy verification failed; nothing restored" }
    }
    # Re-check immediately before replacing: another tool may have just written.
    $preReplace = if (Test-Path -LiteralPath $configPath) { (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash } else { $null }
    if ($preReplace -ne $currentHash) { Fail "config changed by another writer before restore; aborted" }
    Copy-Item -LiteralPath $RollbackBackup -Destination $configPath -Force
    $nowHash = (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash
    $report.rollback = @{ from = $RollbackBackup; before = $currentHash; after = $nowHash; expected = $backupHash; safetyCopy = $safety }
    if ($nowHash -ne $backupHash) {
        # Restore our safety copy only if nobody else touched the file since.
        $stillOurs = (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash -eq $nowHash
        if ($stillOurs -and $safety) { Copy-Item -LiteralPath $safety -Destination $configPath -Force }
        Fail "rollback hash mismatch; previous state restored only if unmodified"
    }
    Write-Host "Rollback complete. SHA-256: $nowHash"
    $report | ConvertTo-Json -Depth 8
    exit 0
}

if (-not (Test-Path -LiteralPath $configPath)) { Fail "config.toml not found: $configPath" }
if ($ProviderId -eq "openai") { Fail "refusing to modify the reserved built-in openai provider" }

$current = Read-ConfigLines $configPath
$info = Find-Provider $current.Lines $ProviderId
if (-not $info.Exists) { Fail "provider '$ProviderId' not found in config.toml; add it first" }

$defaultProvider = $null
foreach ($l in $current.Lines) {
    if ($l -match '^\s*model_provider\s*=\s*"([^"]*)"') { $defaultProvider = $Matches[1]; break }
}

$proposed = Build-ProposedConfig $current.Lines $ProviderId
$proposedPath = Join-Path $CodexHome "repair-proposed.toml"
($proposed -join $current.Eol) + $current.Eol | Set-Content -LiteralPath $proposedPath -Encoding UTF8
$diffText = Show-Diff $current.Lines $proposed

$already = ($defaultProvider -eq $ProviderId -and $info.Capability -eq "unsupported")
if ($already) {
    $report.changes += "no change: default provider is '$ProviderId' and remote_compaction is 'unsupported'"
} else {
    if ($defaultProvider -ne $ProviderId) { $report.changes += "model_provider: '$defaultProvider' -> '$ProviderId'" }
    if ($info.Capability -ne "unsupported") { $report.changes += "model_providers.$ProviderId.capabilities.remote_compaction: '$($info.Capability)' -> 'unsupported'" }
}

Write-Host "=== Preview ==="
Write-Host $diffText
if ($PreviewPath) {
    Set-Content -LiteralPath $PreviewPath -Value $diffText -Encoding UTF8
    Write-Host ("Preview written: " + $PreviewPath)
}

if (-not $Apply) {
    $report.preview = $diffText
    $report.applied = $false
    $report | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $CodexHome "repair-preview.json") -Encoding UTF8
    Write-Host "Preview only. Use -Apply -Yes to modify config.toml."
    exit 0
}
if (-not $Yes) { Fail "-Apply requires -Yes" }
if ($already) {
    $report.applied = $false
    $report | ConvertTo-Json -Depth 8
    Write-Host "Nothing to apply."
    exit 0
}

$validation = Test-ProposedConfig $proposed $ProviderId
$report.validation = $validation
if (-not $validation.ok) { Fail "proposed config failed validation: $($validation | ConvertTo-Json -Compress)" }

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backup = Join-Path $CodexHome ("config.toml.bak-repair-" + $stamp + "-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
Copy-Item -LiteralPath $configPath -Destination $backup -Force
$backupHash = (Get-FileHash -LiteralPath $backup -Algorithm SHA256).Hash
$sourceHash = (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash
if ($backupHash -ne $sourceHash) { Fail "backup copy does not match the live config; nothing written" }
$report.backup = @{ path = $backup; sha256 = $backupHash }

$text = ($proposed -join $current.Eol) + $current.Eol
$tmp = $configPath + ".tmp-repair"
$appliedHash = $null
try {
    if ((Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash -ne $sourceHash) {
        throw "config changed by another writer before apply; aborted"
    }
    [System.IO.File]::WriteAllText($tmp, $text, (New-Object System.Text.UTF8Encoding($false)))
    Move-Item -LiteralPath $tmp -Destination $configPath -Force
    $appliedHash = (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash
    Start-Sleep -Seconds $WaitSeconds
    $after = Read-ConfigLines $configPath
    $afterInfo = Find-Provider $after.Lines $ProviderId
    $afterDefault = $null
    foreach ($l in $after.Lines) {
        if ($l -match '^\s*model_provider\s*=\s*"([^"]*)"') { $afterDefault = $Matches[1]; break }
    }
    $report.applied = $true
    $report.after = @{
        defaultProvider = $afterDefault
        remoteCompaction = $afterInfo.Capability
        sha256 = (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash
        rewritten = ($afterDefault -ne $ProviderId -or $afterInfo.Capability -ne "unsupported")
    }
    $post = Invoke-Codex @("doctor", "--json")
    if ($post.ExitCode -le 1 -and $post.StdOut.Trim().StartsWith("{")) {
        $doc = $post.StdOut | ConvertFrom-Json
        $report.postCheck = @{
            configParse = $doc.checks."config.load".details."config.toml parse"
            defaultProvider = $doc.checks."config.load".details."model provider"
            model = $doc.checks."config.load".details."model"
        }
    }
    if ($report.after.rewritten -or ($report.postCheck -and $report.postCheck.configParse -ne "ok")) {
        # A gateway may have rewritten the file. That new content belongs to it:
        # restore our backup only if the file is still exactly what we wrote.
        $ours = $appliedHash -and ((Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash -eq $appliedHash)
        if ($ours) { Copy-Item -LiteralPath $backup -Destination $configPath -Force }
        $report.rollback = @{ reason = "post-apply check failed or file was rewritten"; restoredFrom = $(if ($ours) { $backup } else { $null }); restored = [bool]$ours }
        $report | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $CodexHome "repair-report.json") -Encoding UTF8
        if ($ours) { Fail "post-apply check failed; restored backup automatically" }
        Fail "post-apply check failed; file was changed by another writer, left untouched"
    }
} catch {
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
    $current = if (Test-Path -LiteralPath $configPath) { (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash } else { $null }
    $ours = $appliedHash -and $current -eq $appliedHash
    if ($ours -and (Test-Path -LiteralPath $backup)) { Copy-Item -LiteralPath $backup -Destination $configPath -Force }
    $report.rollback = @{ reason = "apply threw"; restoredFrom = $(if ($ours) { $backup } else { $null }); restored = [bool]$ours; currentHash = $current }
    $report | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $CodexHome "repair-report.json") -Encoding UTF8
    Fail ("apply failed: " + $_.Exception.Message)
}

$report | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $CodexHome "repair-report.json") -Encoding UTF8
Write-Host "Applied. Backup: $backup"
Write-Host ("Config SHA-256: " + $report.after.sha256)
exit 0
