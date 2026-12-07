<#
.SYNOPSIS
  Read-only Codex/OMP compatibility health check for Windows.
.DESCRIPTION
  Diagnostic mode only. It never edits config.toml, auth.json, sessions, state
  databases or running services. The default output is a console summary.
.PARAMETER CodexHome
  CODEX_HOME to inspect. Defaults to CODEX_HOME, then $env:USERPROFILE\.codex.
.PARAMETER OutputPath
  Optional path for a new report outside CODEX_HOME.
.PARAMETER MaxHistoryFiles
  Maximum rollout files to inspect for compaction items.
.PARAMETER NoReport
  Do not write a JSON report; print only.
#>
[CmdletBinding()]

param(
    [string]$CodexHome = $(if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE ".codex" }),
    [string]$OutputPath = "",
    [int]$MaxHistoryFiles = 10,
    [switch]$NoReport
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
$script:checks = New-Object System.Collections.ArrayList
$script:warnings = 0
$script:fails = 0
$script:notConfigured = 0

function Add-Check {
    param(
        [string]$Id,
        [string]$Status,
        [string]$Summary,
        $Details = $null
    )
    if ($Status -eq "warning") { $script:warnings++ }
    if ($Status -eq "fail") { $script:fails++ }
    if ($Status -eq "not_configured") { $script:notConfigured++ }
    [void]$script:checks.Add([ordered]@{
        id = $Id
        status = $Status
        summary = $Summary
        details = $Details
    })
}

function Find-CommandPath {
    param([string]$Name)
    $application = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue |
                   Select-Object -First 1
    if ($application) { return $application.Source }
    $cmd = Get-Command $Name -CommandType ExternalScript -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

function Invoke-Process {
    param([string]$FilePath, [string[]]$Arguments, [int]$TimeoutSeconds = 60)
    $oldEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $out = & $FilePath @Arguments 2>$null
        $code = $LASTEXITCODE
        if ($null -eq $code) { $code = 0 }
        return @{ ExitCode = $code; StdOut = (($out | Out-String).Trim()); StdErr = "" }
    } catch {
        return @{ ExitCode = -1; StdOut = ""; StdErr = $_.Exception.Message }
    } finally {
        $ErrorActionPreference = $oldEap
    }
}

function Get-ConfigValue {
    param([string[]]$Lines, [string]$Key)
    foreach ($line in $Lines) {
        if ($line -match ('^\s*' + [regex]::Escape($Key) + '\s*=\s*"([^"]*)"')) {
            return $Matches[1]
        }
    }
    return $null
}

function Get-ProviderSections {
    param([string[]]$Lines)
    $providers = @{}
    $current = $null
    foreach ($line in $Lines) {
        if ($line -match '^\s*\[model_providers\.([^\.\]]+)\.capabilities\]\s*$') {
            $current = $Matches[1]
            if (-not $providers.ContainsKey($current)) {
                $providers[$current] = @{ name = $current; remoteCompaction = $null; hasBaseUrl = $false }
            }
            continue
        }
        if ($line -match '^\s*\[model_providers\.([^\]]+)\]\s*$') {
            $current = $Matches[1]
            if (-not $providers.ContainsKey($current)) {
                $providers[$current] = @{ name = $current; remoteCompaction = $null; hasBaseUrl = $false }
            }
            continue
        }
        if ($line -match '^\s*\[') { $current = $null; continue }
        if ($current -and $line -match '^\s*remote_compaction\s*=\s*"([^"]*)"') {
            $providers[$current].remoteCompaction = $Matches[1]
        } elseif ($current -and $line -match '^\s*base_url\s*=\s*"([^"]*)"') {
            $providers[$current].hasBaseUrl = $true
        }
    }
    return $providers
}

function Get-RolloutCompactionSummary {
    param([string]$SessionsRoot, [int]$MaxFiles)
    $result = [ordered]@{
        files = 0; parseErrors = 0; readErrors = 0
        threadIds = @(); compactionItems = 0; triggerItems = 0
        triggerThreads = @(); filesWithItems = @()
    }
    if (-not (Test-Path -LiteralPath $SessionsRoot)) {
        $result["missingRoot"] = $true
        return $result
    }
    $files = Get-ChildItem -LiteralPath $SessionsRoot -Recurse -Filter *.jsonl -File -ErrorAction SilentlyContinue |
             Sort-Object FullName | Select-Object -First $MaxFiles
    foreach ($file in $files) {
        $result.files++
        $sid = $null
        if ($file.Name -match '([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})') { $sid = $Matches[1] }
        $hasCheckpoint = $false
        $hasTrigger = $false
        try {
            $reader = New-Object System.IO.StreamReader($file.FullName, [System.Text.Encoding]::UTF8)
            while ($null -ne ($line = $reader.ReadLine())) {
                if ([string]::IsNullOrWhiteSpace($line)) { continue }
                if ($line.IndexOf('"compaction') -lt 0) { continue }
                try { $obj = $line | ConvertFrom-Json } catch { $result.parseErrors++; continue }
                if (-not $sid -and $obj.payload -and $obj.payload.id) { $sid = [string]$obj.payload.id }
                if ($obj.type -eq 'response_item' -and $obj.payload -and $obj.payload.type) {
                    if ($obj.payload.type -eq 'compaction' -or $obj.payload.type -eq 'context_compaction') { $hasCheckpoint = $true }
                    if ($obj.payload.type -eq 'compaction_trigger') { $hasTrigger = $true }
                }
                if ($obj.type -eq 'compacted' -and $obj.payload -and $obj.payload.replacement_history) {
                    foreach ($item in $obj.payload.replacement_history) {
                        if ($item.type -eq 'compaction' -or $item.type -eq 'context_compaction') { $hasCheckpoint = $true }
                        if ($item.type -eq 'compaction_trigger') { $hasTrigger = $true }
                    }
                }
            }
            $reader.Close()
        } catch {
            $result.readErrors++
        }
        if ($hasCheckpoint) {
            $result.compactionItems++
            if ($sid -and ($result.threadIds -notcontains $sid)) { $result.threadIds += $sid }
            if ($result.filesWithItems.Count -lt 20) { $result.filesWithItems += $file.FullName }
        }
        if ($hasTrigger) {
            if ($sid -and ($result.triggerThreads -notcontains $sid)) { $result.triggerThreads += $sid }
            $result.triggerItems++
        }
    }
    return $result
}

function Get-LogErrorClassification {
    param([string]$CodexHome)
    $counts = [ordered]@{
        http400 = 0; http401 = 0; http403 = 0; http429 = 0; http5xx = 0
        modelNotFound = 0; contextLimit = 0; compactionIncompatible = 0
        timeout = 0; configParse = 0; historyIncompatible = 0; ollamaDown = 0
        scannedFiles = 0
    }
    $dirs = @((Join-Path $CodexHome "log"), (Join-Path $env:LOCALAPPDATA "magpie\logs"))
    foreach ($dir in $dirs) {
        if (-not (Test-Path -LiteralPath $dir)) { continue }
        $logs = Get-ChildItem -LiteralPath $dir -File -ErrorAction SilentlyContinue |
                Sort-Object LastWriteTime -Descending | Select-Object -First 5
        foreach ($log in $logs) {
            $counts.scannedFiles++
            try {
                $lines = Get-Content -LiteralPath $log.FullName -Tail 2000 -ErrorAction Stop
            } catch { continue }
            foreach ($line in $lines) {
                if ($line -match 'HTTP\s+400|status[": ]+400') { $counts.http400++ }
                if ($line -match 'HTTP\s+401|status[": ]+401') { $counts.http401++ }
                if ($line -match 'HTTP\s+403|status[": ]+403') { $counts.http403++ }
                if ($line -match 'HTTP\s+429|status[": ]+429') { $counts.http429++ }
                if ($line -match 'HTTP\s+5\d\d|status[": ]+5\d\d') { $counts.http5xx++ }
                if ($line -match 'model[^"]*not available|not available on OpenAI') { $counts.modelNotFound++ }
                if ($line -match 'context_length_exceeded|context window|maximum context') { $counts.contextLimit++ }
                if ($line -match 'input items of type.*compaction|compaction_trigger') { $counts.compactionIncompatible++ }
                if ($line -match 'ETIMEDOUT|ECONNRESET|request timed out|timeout') { $counts.timeout++ }
                if ($line -match 'unknown variant|failed to parse|invalid configuration|config\.toml') { $counts.configParse++ }
                if ($line -match 'cannot change this thread|thread.*provider') { $counts.historyIncompatible++ }
                if ($line -match 'ECONNREFUSED.*11434|ollama.*refused') { $counts.ollamaDown++ }
            }
        }
    }
    return $counts
}

function Test-Ollama {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect("127.0.0.1", 11434, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne(500)) { return $false }
        $client.EndConnect($iar)
        return $true
    } catch { return $false } finally { $client.Close() }
}

# ---------------------------------------------------------------- checks
if (-not (Test-Path -LiteralPath $CodexHome)) {
    Add-Check "codex_home" "fail" "CODEX_HOME does not exist" @{ path = $CodexHome }
} else {
    Add-Check "codex_home" "ok" "CODEX_HOME exists" @{ path = $CodexHome }
}

$codexPath = Find-CommandPath "codex"
$ompPath = Find-CommandPath "omp"
if (-not $ompPath) {
    $candidate = Join-Path $env:LOCALAPPDATA "omp\omp.exe"
    if (Test-Path -LiteralPath $candidate) { $ompPath = $candidate }
}

if ($codexPath) {
    $v = Invoke-Process $codexPath @("--version") 30
    $version = if ($v.StdOut -match "\b\d+\.\d+\.\d+\b") { $Matches[0] } else { "version unavailable" }
    Add-Check "codex.version" $(if ($v.ExitCode -eq 0) { "ok" } else { "fail" }) $version @{ path = $codexPath }
} else {
    Add-Check "codex.version" "fail" "codex executable not found on PATH" @{}
}

if ($ompPath) {
    $v = Invoke-Process $ompPath @("--version") 30
    Add-Check "omp.version" $(if ($v.ExitCode -eq 0) { "ok" } else { "warning" }) "OMP version command checked" @{}
} else {
    Add-Check "omp.version" "warning" "omp executable not found" @{}
}

# Doctor JSON (read-only). CODEX_HOME is process-scoped and restored.
$oldCodexHome = $env:CODEX_HOME
$doctor = $null
try {
    $env:CODEX_HOME = $CodexHome
    if ($codexPath) {
        $doctorRun = Invoke-Process $codexPath @("doctor", "--json") 120
        if ($doctorRun.ExitCode -le 1 -and $doctorRun.StdOut.Trim().StartsWith("{")) {
            $doctor = $doctorRun.StdOut | ConvertFrom-Json
        } else {
            Add-Check "codex.doctor" "warning" "doctor --json unavailable" @{}
        }
    }
} finally {
    if ($null -eq $oldCodexHome) { Remove-Item Env:CODEX_HOME -ErrorAction SilentlyContinue } else { $env:CODEX_HOME = $oldCodexHome }
}

if ($doctor) {
    $doctorOk = $true
    foreach ($key in @("config.load", "auth.credentials", "installation", "runtime.provenance", "state.paths")) {
        $check = $doctor.checks.$key
        if ($check) {
            $status = if ($check.status -eq "ok") { "ok" } elseif ($check.status -eq "fail") { "fail" } else { "warning" }
            # "No credentials yet" is an uninitialised install, not a broken
            # credential. Only this exact state is reclassified; any other auth
            # failure still counts as a failure.
            if ($key -eq "auth.credentials" -and $check.status -eq "fail" -and
                $check.summary -eq "no Codex credentials were found") {
                $status = "not_configured"
            }
            if ($status -eq "fail") { $doctorOk = $false }
            $summary = if ($status -eq "not_configured") { "Codex credentials are not configured" } else { "Codex doctor reported $status" }
            $details = @{}
            if ($key -eq "config.load" -and $check.details) {
                $details["parsed"] = ($check.details."config.toml parse" -eq "ok")
            }
            Add-Check ("doctor." + $key) $status $summary $details
        }
    }
    $parity = $doctor.checks."state.rollout_db_parity"
    if ($parity) {
        $status = if ($parity.status -eq "ok") { "ok" } elseif ($parity.status -eq "fail") { "fail" } else { "warning" }
        Add-Check "doctor.rollout_db_parity" $status "Codex checked rollout database consistency" @{
            missingActiveRows = $parity.details."rollout DB missing active rows"
            duplicateThreadIds = $parity.details."rollout DB duplicate rollout thread ids"
            archivedMismatches = $parity.details."rollout DB archive mismatches"
        }
    }
}

# Config file and backup hashes.
$configPath = Join-Path $CodexHome "config.toml"
$configLines = @()
if (Test-Path -LiteralPath $configPath) {
    $configLines = Get-Content -LiteralPath $configPath -Encoding UTF8 -ErrorAction Stop
    $configHash = (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash
    $backups = Get-ChildItem -LiteralPath $CodexHome -Filter "config.toml.bak*" -File -ErrorAction SilentlyContinue |
               Sort-Object LastWriteTime -Descending
    $backupInfo = @()
    foreach ($b in ($backups | Select-Object -First 3)) {
        $backupInfo += @{ name = $b.Name; sha256 = (Get-FileHash -LiteralPath $b.FullName -Algorithm SHA256).Hash }
    }
    Add-Check "config.hash" "ok" "config.toml hash and backups recorded" @{
        config = $configHash
        backups = $backupInfo
    }

    $defaultProvider = Get-ConfigValue $configLines "model_provider"
    $model = Get-ConfigValue $configLines "model"
    $catalog = Join-Path $CodexHome "magpie-desktop-models.json"
    $catalogRef = Get-ConfigValue $configLines "model_catalog_json"
    if ($catalogRef) {
        # Interpret the conventional Windows TOML basic-string path without
        # following arbitrary references during the file presence check.
        $catalogRef = $catalogRef.Replace('\\', '\').Replace('/', '\')
        if ($catalogRef -cne "magpie-desktop-models.json" -and
            $catalogRef -cne [System.IO.Path]::GetFullPath($catalog)) {
            Add-Check "model.catalog" "fail" "unsupported Catalog path; use the fixed file within CODEX_HOME" @{}
        } elseif (Test-Path -LiteralPath $catalog -PathType Leaf) {
            Add-Check "model.catalog" "ok" "configured in-home Catalog file exists" @{}
        } else {
            Add-Check "model.catalog" "fail" "configured in-home Catalog file is missing" @{}
        }
    } elseif (Test-Path -LiteralPath $catalog -PathType Leaf) {
        Add-Check "model.catalog" "warning" "catalog file exists but model_catalog_json is not set" @{}
    } else {
        Add-Check "model.catalog" "ok" "no model catalog configured" @{}
    }
    $providers = Get-ProviderSections $configLines
    Add-Check "model.routing" "ok" "default model/provider read from config" @{
        modelConfigured = [bool]$model
        customProvider = [bool]($defaultProvider -and $defaultProvider -ne "openai")
        providerCount = $providers.Count
    }
    if ($defaultProvider -and $providers.ContainsKey($defaultProvider)) {
        $cap = $providers[$defaultProvider].remoteCompaction
        $status = "ok"
        $summary = "default provider compaction setting checked"
        if ($defaultProvider -eq "openai" -and $cap -ne "v2") {
            $status = "warning"; $summary = "default provider openai but remote_compaction is not v2"
        }
        if ($defaultProvider -ne "openai" -and $cap -ne "unsupported") {
            $status = "warning"; $summary = "third-party default provider without remote_compaction=unsupported"
        }
        Add-Check "compaction.setting" $status $summary @{}
    }
    if ($providers.ContainsKey("openai")) {
        Add-Check "provider.openai" "ok" "built-in openai provider remains configured" @{ hasBaseUrl = $providers["openai"].hasBaseUrl }
    }
} else {
    Add-Check "config.hash" "fail" "config.toml missing" @{ path = $configPath }
}

# History compatibility (read-only, no message content emitted).
$history = Get-RolloutCompactionSummary (Join-Path $CodexHome "sessions") $MaxHistoryFiles
$historyStatus = "ok"
if ($history.Contains("missingRoot")) { $historyStatus = "warning" }
if ($history.parseErrors -gt 0 -or $history.readErrors -gt 0) { $historyStatus = "warning" }
Add-Check "history.compaction" $historyStatus ("{0} threads with checkpoints, {1} trigger records" -f $history.compactionItems, $history.triggerItems) $history

# Log error classification (counts only; no log text).
$errors = Get-LogErrorClassification $CodexHome
$errStatus = if (($errors.http400 + $errors.compactionIncompatible + $errors.modelNotFound + $errors.configParse) -gt 0) { "warning" } else { "ok" }
Add-Check "logs.classification" $errStatus "recent log error classes counted" $errors

# Ollama optional.
$ollama = Test-Ollama
Add-Check "ollama.service" $(if ($ollama) { "ok" } else { "warning" }) $(if ($ollama) { "127.0.0.1:11434 accepting connections" } else { "127.0.0.1:11434 not running (optional)" }) @{ port = 11434; running = $ollama }

# Desktop vs CLI config surface.
$desktopConfigs = @(
    (Join-Path $env:APPDATA "Codex\config.toml"),
    (Join-Path $env:LOCALAPPDATA "Codex\config.toml")
) | Where-Object { Test-Path -LiteralPath $_ }
if ($desktopConfigs.Count -eq 0) {
    Add-Check "desktop.config" "ok" "desktop and CLI share CODEX_HOME/config.toml (no separate desktop config found)" @{}
} else {
    $diff = @()
    $cliHash = if (Test-Path -LiteralPath $configPath) { (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash } else { $null }
    foreach ($dc in $desktopConfigs) {
        $dh = (Get-FileHash -LiteralPath $dc -Algorithm SHA256).Hash
        $diff += @{ path = $dc; sha256 = $dh; sameAsCli = ($dh -eq $cliHash) }
    }
    $same = ($diff | Where-Object { -not $_.sameAsCli }).Count -eq 0
    Add-Check "desktop.config" $(if ($same) { "ok" } else { "warning" }) $(if ($same) { "desktop and CLI configs match" } else { "desktop and CLI configs differ" }) @{ configs = $diff }
}

$overall = if ($script:fails -gt 0) { "fail" } elseif ($script:warnings -gt 0) { "warning" } else { "ok" }
$newUser = [ordered]@{
    agentcrkitReady = ($script:fails -eq 0)
    localConfigOk = -not ($script:checks | Where-Object { $_.id -like "config.*" -and $_.status -eq "fail" })
    modelAccessConfigured = ($script:notConfigured -eq 0)
    notConfiguredChecks = @($script:checks | Where-Object { $_.status -eq "not_configured" } | ForEach-Object { $_.id })
}
$report = [ordered]@{
    tool = "CodexHealthCheck"
    version = 1
    generatedAt = (Get-Date).ToUniversalTime().ToString("o")
    codexHome = $CodexHome
    overallStatus = $overall
    newUser = $newUser
    checks = $script:checks
    note = "Read-only diagnostic. No config, auth, session, database, or environment changes were made."
}

if ($OutputPath -and -not $NoReport) {
    $dest = [System.IO.Path]::GetFullPath($OutputPath)
    $private = [System.IO.Path]::GetFullPath($CodexHome).TrimEnd('\') + '\'
    if ($dest.StartsWith($private, [StringComparison]::OrdinalIgnoreCase) -or
        [System.IO.Path]::GetFileName($dest) -in @("config.toml", "auth.json", "manifest.json", "magpie-desktop-models.json") -or
        [System.IO.Path]::GetFileName($dest) -match '[:. ]$|:') {
        throw "Choose a new report file outside CODEX_HOME."
    }
    $parent = [System.IO.DirectoryInfo]::new([System.IO.Path]::GetDirectoryName($dest))
    while ($parent) {
        if (-not $parent.Exists -or ($parent.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
            throw "Report parent must exist and must not use a reparse point."
        }
        $parent = $parent.Parent
    }
    $stream = [System.IO.File]::Open($dest, [System.IO.FileMode]::CreateNew)
    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes(($report | ConvertTo-Json -Depth 8))
        $stream.Write($bytes, 0, $bytes.Length)
    } finally { $stream.Dispose() }
    Write-Host "Health report created. Review local paths and metadata before sharing."
}
foreach ($c in $script:checks) {
    $icon = if ($c.status -eq "ok") { "[ok]  " } elseif ($c.status -eq "warning") { "[warn]" } elseif ($c.status -eq "not_configured") { "[todo]" } else { "[fail]" }
    Write-Host ("{0} {1}: {2}" -f $icon, $c.id, $c.summary)
}
Write-Host ("Overall: {0} ({1} warnings, {2} failures, {3} not configured)" -f $overall, $script:warnings, $script:fails, $script:notConfigured)
if ($script:notConfigured -gt 0) {
    Write-Host "Not configured: model service credentials are missing. AgentCRKit itself is installed; sign in or set an API key to use model features."
}
if ($script:fails -gt 0) { exit 2 } elseif ($script:warnings -gt 0) { exit 1 } else { exit 0 }
