# AgentCRKit

**AI Coding Agent Compatibility & Recovery Toolkit**

*Protect. Repair. Recover.*

AgentCRKit is a local toolkit for diagnosing, previewing, backing up, repairing,
and rolling back Codex configuration on Windows. It also selects a Codex model
for a configured local gateway. Diagnostics can start before model credentials
are configured.

> **Unofficial project.** AgentCRKit is not affiliated with, endorsed by, or
> sponsored by OpenAI, DeepSeek, Command Code, Magpie, OMP, or any other vendor
> named in this repository. Product names are used only to describe compatibility.

> **Status: v0.1.0-rc.1 — release candidate, human review required.** MIT
> licensed. Live model route qualification is blocked pending hard budget controls.
> See [License status](#license-status).

Created and maintained by [Dingling Wu](https://github.com/wdlrlggl).

## Release evidence

Current verification covers isolated Windows PowerShell 5.1 and Python 3.11,
using Codex CLI 0.174.0 for local configuration parsing. See the [support matrix](docs/FEATURE_SUPPORT_MATRIX.md)
for test counts, fault injection, and host limits.

Historical evidence includes three protected Codex runs, one non-interactive OMP
run and a single long-context rollout. A real local Magpie process passed its
loopback health check.

Model evidence for this candidate:

- One real GPT response was correlated to an exact gateway `response_id`, with
  provider `codex` and the expected served model. That request came from a
  disclosed preflight mistake, so the formal GPT baseline run (R1) was **not**
  executed.
- The DeepSeek run (R2) passed end to end through the documented `SwitchModel`
  path: preview, explicit apply, local Codex parse, one real response, and exact
  gateway correlation with provider `commandcode`.
- No reverse GPT call was made. Only these two exact targets are evidenced; no
  claim is made for other GPT, DeepSeek or third-party models, aliases, or `auto/*`
  route groups. The automatic paid `-Probe` remains `BLOCKED`.

Still unverified: vendor-side internal model identity beyond the gateway's served
field, hard cost bounds, 256K/1M context, OMP interactive TUI, PowerShell 7,
desktop automation, and real history migration. Private Skills, vendor binaries
and the experimental Lab are outside this release.

## Why it exists

Coding agents fail in ways that look alike but need different fixes:

- A gateway or model manager rewrites `~/.codex/config.toml` and silently drops
  `model_provider` or `model_catalog_json`, so Codex fails to load.
- A custom provider does not support remote compaction, and long tasks fail with
  HTTP 400 or lose critical instructions after a compaction.
- The model catalog file is deleted or corrupted, and the error (`os error 2`)
  looks like a Codex bug rather than a missing file.
- A switch between GPT and a third-party model leaves the config half-written and
  threads pointing at the wrong provider.

AgentCRKit treats these as *configuration and recovery* problems: it reads state,
explains the root cause, produces a diff, and only writes after validation and a
verified backup.

## What it is not

- Not an API proxy, gateway, or model router. Your existing gateway stays in place.
- Not a way to move to an "unlimited" model. Provider limits still apply.
- Not a context-window guarantee. It never claims 128K/256K/1M support unless a
  real run demonstrated it.
- Not a session editor. It never rewrites, deletes, or migrates your history by
  default.

## Components

| Entry point | Role | Writes? |
|---|---|---|
| `CodexHealthCheck.ps1` | Diagnostics for config, catalog, compaction, history and error classes | Optional JSON report |
| `CodexCompatibilityRepair.ps1` | Preview, apply or roll back the provider compaction fix | Apply with `-Apply -Yes`, rollback with `-Yes` |
| `CodexConfigVault.ps1` | Catalog recovery, verified LKG backups, atomic writes and rollback | Explicit backup, apply or rollback |
| `SwitchModel.ps1` | Selects an exact Catalog model for the local gateway | Apply with `-Apply -Yes`. The `-Probe` flag returns `BLOCKED` while upstream budgets cannot be enforced. |
| `ContextKeeper.ps1` | Persistent facts, stage gates, checkpoints, resume, handoff | Project directory |
| `SessionMigrator.ps1` | Local handoff extraction with heuristic redaction | Output folder |

## Requirements

- Windows 11 with Windows PowerShell 5.1 for the verified workflow. Windows 10
  and PowerShell 7 have no Phase 0.12 acceptance run.
- Python 3.11+ on `PATH` (`python` or `py`)
- Codex CLI for local config validation (install separately)
- A configured local Magpie gateway is required for model switching; OMP detection is informational

No third-party Python packages are required; the code uses the standard library
only.

## Install

The release is a self-contained folder. Copy it anywhere you control, then run
from that folder. No installer writes to `%USERPROFILE%\.codex` at rest.

```powershell
Set-Location -LiteralPath "<extracted-AgentCRKit-folder>"
python --version
codex --version
powershell.exe -NoProfile -Command '$PSVersionTable.PSVersion'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\CodexHealthCheck.ps1 -NoReport
```

Double-click `QuickStart.bat` or `HealthCheck.bat` for the health check,
`VaultDiagnose.bat` for Vault diagnosis, and `RepairPreview.bat` for the
compatibility preview. These launchers return the diagnostic exit code after
the pause. Install Python and Codex independently if the checks report a
missing dependency. An empty Codex home reports setup issues until you add
a configuration and configure credentials.

### Uninstall

Delete the folder. AgentCRKit creates no services, scheduled tasks, PATH entries,
or registry keys. Files it may create inside `~/.codex`
(`config-backups/`, `model-switch-ledger.jsonl`) are retained. Output explicitly
requested outside Codex home is also retained.

## Quick start

```powershell
# 1. Diagnose (read-only)
.\CodexHealthCheck.ps1

# 2. Inspect the vault and any known-good backup
.\CodexConfigVault.ps1 -Diagnose

# 3. Create a verified known-good backup (config + catalog, never auth.json)
.\CodexConfigVault.ps1 -CreateLkg

# 4. Preview a repair; then optionally apply it
.\CodexConfigVault.ps1 -Repair
.\CodexConfigVault.ps1 -Repair -Apply -Yes

# 5. Roll back to a specific verified backup
.\CodexConfigVault.ps1 -Rollback "<lkg-folder>" -Yes
```

Long-task protection:

```powershell
.\ContextKeeper.ps1 --project C:\work\my-project --init --goal "Ship v1" `
  --constraint "data.csv must remain byte-identical" `
  --forbidden data.csv --test-command "python -m unittest -q"
.\ContextKeeper.ps1 --project C:\work\my-project --checkpoint stage1 --run-tests
.\ContextKeeper.ps1 --project C:\work\my-project --verify --run-tests
```

Use `--run-tests` only after reviewing the saved shell command in a trusted
project. By default ContextKeeper skips execution and reports that required
tests need authorization. Use `--no-require-tests` for facts, hashes and stage
checks without running a command.

For an isolated first run, use a Windows PowerShell window dedicated to the
trial. Set `CODEX_HOME` there so the command-line and batch launchers use the
same directory. The explicit `-CodexHome` option takes precedence.

```powershell
$env:CODEX_HOME = Join-Path $env:TEMP ("AgentCRKit Trial " + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $env:CODEX_HOME
.\CodexHealthCheck.ps1 -NoReport
Copy-Item -LiteralPath .\tests\fixtures\config.toml -Destination $env:CODEX_HOME
Copy-Item -LiteralPath .\tests\fixtures\magpie-desktop-models.json -Destination $env:CODEX_HOME
.\CodexConfigVault.ps1 -CreateLkg
.\CodexConfigVault.ps1 -Diagnose
```

Use the printed LKG directory in the rollback command. Keep the synthetic
fixtures in the trial home. Close the trial window to discard its environment
variable changes.

## Configuration example

AgentCRKit repairs an existing `config.toml`; it does not generate one from
scratch. A third-party provider that must use local compaction needs a capability
block like this (values are illustrative):

```toml
model = "<provider>/<model-id>"
model_provider = "magpie"
model_catalog_json = "magpie-desktop-models.json"
model_auto_compact_token_limit = 40000

[model_providers.magpie]
name = "magpie"
base_url = "http://127.0.0.1:3425/v1"
wire_api = "responses"

[model_providers.magpie.capabilities]
remote_compaction = "unsupported"
```

The gateway's base URL and provider ID are environment-specific. Never commit a
real `config.toml`; use the template in `examples/`.

Local snapshots preserve full config and Catalog bytes and can include inline
credentials. The backup roles exclude `auth.json`. Store the Codex home under
your user account with restricted access, and keep snapshots and switch ledgers
out of source control and uploads.

## Health diagnosis

`CodexHealthCheck.ps1` reports machine-readable checks (JSON) and a console
summary. Exit codes: `0` clean, `1` warnings, `2` failures, `3` missing Python.
The health check is read-only; it inspects history metadata and compaction events.

## Configuration repair

`CodexConfigVault.ps1` follows a strict order:

1. Diagnose the current state.
2. Build a proposal and validate it with the installed `codex doctor --json` in a
   temporary `CODEX_HOME`.
3. Snapshot the current state (`FAULT_STATE`).
4. Re-check the file hash immediately before writing (aborts on concurrent writer).
5. Write atomically, re-validate, then create a `VERIFIED_LKG` backup.
6. On failure, verify the safety snapshot and undo only provable writes that
   still match their intended bytes. Report conflicts or incomplete recovery.

Use CompatibilityRepair with `-ProviderId` for the config-only compaction fix.
Use its returned `backup` directory with `-RollbackBackup <directory> -Yes`.
Legacy standalone compatibility backups have no integrity manifest and cannot
be restored through this entry point. Vault uses a separate verified LKG format.

ModelSwitch applies `-Apply -Yes` to the Codex config for an existing local
gateway. Preview checks the exact Catalog slug, Codex's local parser, and the
gateway TCP connection without modifying the target files. Check
`readyToApplyLocally` before choosing to apply. A local switch reports
`upstreamRouteStatus: NOT_VERIFIED`. The current `-Probe` entry returns
`BLOCKED` before applying or sending a request because actual upstream request
and cost bounds have yet to be verified.

The `lkg` value that ModelSwitch returns is a **snapshot taken after** the switch,
so it is not an undo point for that switch. To be able to undo a switch, create a
verified backup first and roll back to that one:

```powershell
# Before switching: one verified snapshot of the current, working config.
.\CodexConfigVault.ps1 -CreateLkg

# Switch, then revert with the LKG directory printed above.
.\SwitchModel.ps1 -Target deepseek -Apply -Yes
.\CodexConfigVault.ps1 -Rollback "<printed-lkg-folder>" -Yes
```

`CodexConfigVault.ps1 -Rollback` accepts a verified LKG directory only. The
`FAULT_STATE` snapshot is internal transaction state and has no rollback command;
do not pass it to `-Rollback`.

## Backup and recovery

Vault accepts `magpie-desktop-models.json` or its exact absolute path directly
inside the selected Codex home. Links, protected names and other targets are
rejected. LKG keeps the original config bytes. Switching writes a portable
relative reference. An LKG that contains an absolute reference stays tied to
its original home. To migrate it, select the fixed relative basename in
working config and create a fresh LKG for the new home. Repair can replace a
stale reference without opening or writing to the stale path. Use a verified
LKG to restore syntactically invalid TOML.

## Security

Configuration writes require authorization and verify known payloads. Per-file
atomic replacement and hash checks narrow race windows. Another writer can
still intervene between checks and replacement, and multi-file operations are
not globally atomic. Review explicit conflicts before retrying.

SessionMigrator writes into an empty output directory outside Codex home.
Its redaction is heuristic. Review local and third-party handoffs before sharing.
See [SECURITY.md](SECURITY.md) for private files and reporting.

## Feature support matrix

See the [feature support matrix](docs/FEATURE_SUPPORT_MATRIX.md).

## Known issues

- Magpie may rewrite `config.toml` after a model refresh; re-run `-Diagnose` and
  restore from LKG. There is no verified way to pin its target provider.
- Switching providers on an existing thread is rejected by Codex; start a new
  session or use a ContextKeeper handoff.
- The interactive OMP TUI is not automated.
- Desktop UI clicks are not automated; config changes may need an app restart.

## Roadmap

- Verified provider-isolation matrix across gateways.
- Machine-checked long-context tiers with reproducible fixtures.
- Non-Windows parity for the diagnostics core.
- Signed release artifacts and an SBOM for a future release.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Security reports: [SECURITY.md](SECURITY.md).

## License status

AgentCRKit is released under the **MIT License**. See [LICENSE](LICENSE).

Copyright (c) 2026 Dingling Wu.

This grant covers AgentCRKit's own code only. It does not extend to OpenAI,
DeepSeek, Command Code, Magpie, OMP, or any other third-party software, model, or
content.
