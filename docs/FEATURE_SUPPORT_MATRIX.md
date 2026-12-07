# Feature Support Matrix

Statuses: **VERIFIED** (reproduced in this phase, with evidence),
**PARTIALLY_VERIFIED** (historical or partial evidence only),
**EXPERIMENTAL** (code exists, limited or no evidence),
**NOT_VERIFIED** (no evidence for the current claim),
**UNSUPPORTED** (cannot work by design), **FAILED** (attempted, failed).

Phase 0 results were produced on Codex CLI **0.174.0**, Windows PowerShell 5.1,
Python **3.11.9**, on 2026-12-07. Rows marked *historical* come from the COMA2
RC1.1/RC1.2 reports and were **not** re-run here; they are not presented as this
release's proof.

## Core

| Capability | This phase | Historical | Evidence / notes |
|---|---|---|---|
| Codex recommended configuration (provider + `remote_compaction`) | PARTIALLY_VERIFIED | VERIFIED | The rule is re-confirmed against Codex 0.174: provider needs a non-empty `name`; capability table is accepted (see `docs/DISCOVERIES.md`). A real long coding task was not re-run (cost). |
| Third-party model access through a gateway | PARTIALLY_VERIFIED | VERIFIED | Requires a running gateway and paid credentials; not exercised this phase. |
| Model catalog loading | VERIFIED | VERIFIED | Real `codex doctor` load with a synthetic catalog after correcting the fixture schema. |
| `model_catalog_json` anomaly diagnosis | VERIFIED | VERIFIED | Vault detects missing file, unreferenced file, invalid JSON, model mismatch. |
| CodexConfigVault LKG create/diagnose | VERIFIED | VERIFIED | Clean-install lab: diagnose → CreateLkg → diagnose, all on an isolated `CODEX_HOME`. |
| Configuration repair (preview/apply) | VERIFIED | VERIFIED | Lab: repair applied, post-check passed, LKG written, config hash recorded. |
| Rollback | VERIFIED | VERIFIED | Lab: rollback restored the exact pre-repair bytes (SHA-256 compared). |
| Health check | VERIFIED | VERIFIED | Read-only JSON output; detects version/config/catalog/compaction. |
| ContextKeeper init / checkpoint / verify | VERIFIED | VERIFIED | Lab project with a failing-test stage and a passing-test stage; forbidden-file hash change detected. |
| Backup contains no `auth.json` | VERIFIED | VERIFIED | Unit test `test_backup_contains_no_auth` plus manual lab inspection. |
| Concurrent-writer protection | VERIFIED | VERIFIED | Unit tests abort on changed hash; lab unaffected. |

## Integrations

| Capability | This phase | Historical | Notes |
|---|---|---|---|
| OMP Protected mode | NOT_VERIFIED | PARTIALLY_VERIFIED | 1/1 non-interactive historical run. Not re-run. |
| OMP interactive TUI | NOT_VERIFIED | NOT_VERIFIED | No PTY automation in this lab. |
| Command Code compatibility | NOT_VERIFIED | PARTIALLY_VERIFIED | Historical real calls; the account was out of credits. |
| Magpie gateway switching | PARTIALLY_VERIFIED | VERIFIED | `SwitchModel` logic covered by 13 unit tests; a real switch needs a running gateway. |
| Real route probe (`-Probe`) | NOT_VERIFIED | VERIFIED | Requires a paid call; not authorized this phase. |

## Context tiers

| Tier | Status | Basis |
|---|---|---|
| 16K / 32K | UNSUPPORTED (recommended) | Historical observation of compaction thrash; do not use. |
| 64K | PARTIALLY_VERIFIED | Historical 128K run compacted at a 64K threshold; not re-run. |
| 128K | NOT_VERIFIED (this phase) | One historical rollout reached ~143K input with one compaction; single observation only. |
| 256K | NOT_VERIFIED | No run. |
| 1M | NOT_VERIFIED | No run. |

No tier above 128K is claimed. A vendor's stated window or a successful config
write is **not** evidence of support.

## Lifecycle

| Capability | Status | Notes |
|---|---|---|
| Clean install into isolated home | VERIFIED | Folder copy + isolated `CODEX_HOME`; no writes to the real `~/.codex`. |
| Uninstall | VERIFIED (by design) | Folder deletion; no services, tasks, or registry entries. |
| New-user environment initialisation | PARTIALLY_VERIFIED | Documented; no installer exists by design. |
| Real history migration | UNSUPPORTED (by policy) | Read-only handoff only; forking requires explicit per-session authorization. |
