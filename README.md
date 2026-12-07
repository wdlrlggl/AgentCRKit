# AgentCRKit

**AI Coding Agent Compatibility & Recovery Toolkit**

*Protect. Repair. Recover.*

AgentCRKit is a local-first, Windows-oriented toolkit for keeping AI coding agents
(Codex, OMP, and third-party model providers wired through a local gateway such as
Magpie) working when configuration, model routing, or long-context sessions break.
It diagnoses, previews, backs up, repairs, and rolls back. It does not proxy API
traffic and it does not require your credentials.

> **Unofficial project.** AgentCRKit is not affiliated with, endorsed by, or
> sponsored by OpenAI, DeepSeek, Command Code, Magpie, OMP, or any other vendor
> named in this repository. Product names are used only to describe compatibility.

> **Status: v0.1.0-rc.1 — release candidate, human review required.** MIT
> licensed. See [License status](#license-status).

Created and maintained by [Dingling Wu](https://github.com/wdlrlggl).

## What is verified, and what is not

| Bucket | Contents |
|---|---|
| **Verified for this release** | Config/catalog diagnosis; verified LKG backup; repair with preview, validation and auto-restore; byte-identical rollback; concurrent-writer abort; ContextKeeper stage gates and forbidden-file hashes; packaging/privacy guards; 74 automated tests; clean install from the tracked file list. |
| **Verified historically (not re-run)** | Three protected Codex long-task runs (3/3), one OMP protected run, one 128K rollout with a single compaction. |
| **Experimental** | Model switch through a live gateway (requires your own gateway and quota). |
| **Not verified** | 256K and 1M context; OMP interactive TUI; desktop UI automation; real history migration. |
| **Not included** | Skills bundle (`switch-gpt`, `switch-deepseek`, `coma2-health`); any vendor binary, SDK, model, key, or session data. |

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
| `CodexHealthCheck.ps1` | Read-only diagnostics: config, catalog, compaction, history, error classes | No |
| `CodexCompatibilityRepair.ps1` | Preview/apply/rollback the minimal provider + `remote_compaction` fix | Only with `-Apply -Yes` |
| `CodexConfigVault.ps1` | Vault V2: catalog recovery, verified LKG backups, atomic writes, rollback | Only with `-Apply -Yes` |
| `SwitchModel.ps1` | Guarded GPT/DeepSeek switch; restores keys the gateway dropped; optional route probe | Yes (config only) |
| `ContextKeeper.ps1` | Persistent facts, stage gates, checkpoints, resume, handoff | Project directory |
| `SessionMigrator.ps1` | Read-only handoff extraction with secret redaction | Output folder |

## Requirements

- Windows 10/11
- Windows PowerShell 5.1 (verified). PowerShell 7 is not verified.
- Python 3.11+ on `PATH` (`python` or `py`)
- Codex CLI or desktop app (this toolkit does not ship Codex)
- Optional: OMP, Magpie/another gateway, a third-party provider account

No third-party Python packages are required; the code uses the standard library
only.

## Install

The release is a self-contained folder. Copy it anywhere you control, then run
from that folder. No installer writes to `%USERPROFILE%\.codex` at rest.

```powershell
cd C:\path\to\AgentCRKit
powershell -NoProfile -ExecutionPolicy Bypass -File .\CodexHealthCheck.ps1 -NoReport
```

Double-click helpers: `HealthCheck.bat` (read-only), `VaultDiagnose.bat`
(read-only), `RepairPreview.bat` (preview only).

### Uninstall

Delete the folder. AgentCRKit creates no services, scheduled tasks, PATH entries,
or registry keys. Files it may create inside `~/.codex`
(`config-backups/`, `model-switch-ledger.jsonl`, `repair-preview.json`,
`repair-report.json`) are listed in `docs/` and can be deleted manually.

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
.\ContextKeeper.ps1 --project C:\work\my-project --checkpoint stage1
.\ContextKeeper.ps1 --project C:\work\my-project --verify
```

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
base_url = "http://127.0.0.1:3425/v1"
wire_api = "responses"

[model_providers.magpie.capabilities]
remote_compaction = "unsupported"
```

The gateway's base URL and provider ID are environment-specific. Never commit a
real `config.toml`; use the template in `examples/`.

Credentials are read from the environment or from your existing Codex login.
AgentCRKit neither stores nor prints API keys, and its backups deliberately
exclude `auth.json`.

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
6. On any failure, restore the fault snapshot and report the error.

## Backup and recovery

Backups contain `config.toml` and the referenced model catalog only, plus a
manifest of SHA-256 hashes. `auth.json` is never copied. LKG backups are validated
against the current Codex major/minor version before use.

## Security

- Default mode is read-only; destructive actions require `-Apply -Yes`.
- Concurrent writer detection prevents clobbering another tool's changes.
- Session handoff redacts likely credentials and never executes recorded commands.
- See [SECURITY.md](SECURITY.md) for the threat model and reporting process.

## Feature support matrix

See [docs/FEATURE_SUPPORT_MATRIX.md](docs/FEATURE_SUPPORT_MATRIX.md). Statuses are
`VERIFIED`, `PARTIALLY_VERIFIED`, `EXPERIMENTAL`, `NOT_VERIFIED`, `UNSUPPORTED`,
`FAILED`. Long-context tiers are **not** asserted on the basis of a vendor claim
or a config field; only observed runs count.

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
- Signed release artifacts and an SBOM once the license is finalized.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Security reports: [SECURITY.md](SECURITY.md).

## License status

AgentCRKit is released under the **MIT License**. See [LICENSE](LICENSE).

Copyright (c) 2026 Dingling Wu.

This grant covers AgentCRKit's own code only. It does not extend to OpenAI,
DeepSeek, Command Code, Magpie, OMP, or any other third-party software, model, or
content.
