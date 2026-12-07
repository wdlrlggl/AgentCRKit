# Architecture

AgentCRKit is a set of small, independent command-line tools around one shared
idea: **read first, propose, validate, back up, then write — and always be able to
roll back.**

## Layout

```
AgentCRKit/
├─ *.ps1 / *.bat          thin entry points (argument forwarding only)
├─ core/
│  ├─ config_repair_v2.py   CodexConfigVault (diagnose/repair/rollback)
│  ├─ model_switch.py       guarded model switch (imports the vault)
│  ├─ contextkeeper.py      facts, stage gates, checkpoints
│  ├─ build_handoff.py      read-only session handoff with redaction
│  ├─ CodexHealthCheck.ps1  read-only diagnostics
│  ├─ CodexCompatibilityRepair.ps1  minimal provider/capability fix
│  └─ …                     metrics, compaction guard
├─ tests/                  unittest suite (temporary homes only)
├─ examples/               synthetic config and catalog templates
└─ docs/
```

## Trust boundaries

- **Configuration** (`~/.codex/config.toml`, model catalog): read; written only
  after `-Apply -Yes`.
- **Credentials** (`auth.json`): never read into reports, never copied, never
  printed.
- **Sessions/history**: read-only handoff; never rewritten.
- **Network**: only `-Probe` and the model switch itself (through the user's
  gateway) make calls.

## Write protocol (Vault)

1. Parse current config and catalog.
2. Build a proposal (no blind string replacement).
3. Validate with `codex doctor --json` in a temporary `CODEX_HOME`.
4. Hash the live file; write a `FAULT_STATE` snapshot.
5. Re-hash immediately before writing; abort on change.
6. Atomic replace, post-validate, create `VERIFIED_LKG`.
7. On failure, restore the snapshot; report instead of retrying in a loop.

## Why Python for the engine

Windows PowerShell is the entry surface users expect; Python 3.11 standard
library gives reproducible text/toml-adjacent parsing, hashing, and structured
JSON without third-party dependencies. No package installation is required.
