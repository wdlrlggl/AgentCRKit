# Changelog

## 0.1.0-rc.1 — 2026-12-07

Initial public release candidate under the AgentCRKit name. Functionality is
carried over from the project's earlier RC1.1 / RC1.2 line and re-verified in
this repository.

### Phase 0.12 route qualification

- Compare exact reported model and provider identities in correlated gateway evidence.
  A successful response leaves the route unverified when evidence is missing or differs.
- Block the paid Probe entry before configuration writes or network calls while
  verified upstream request and cost bounds are unavailable.
- Verified local model configuration workflows and the real Magpie health check.
  GPT and DeepSeek upstream responses remain unverified.

### Phase 0.11 product acceptance

- Model preview checks the exact Catalog slug and distinguishes local readiness
  from upstream route verification.
- Vault and ModelSwitch accept the exact absolute path to the fixed Catalog
  within Codex home. LKG retains original bytes and switch applies a relative path.
- Windows batch launchers honor the selected Codex home and return the
  diagnostic exit code after the pause. Missing optional CLI tools no longer
  interrupt the health check.

### Phase 0.10.2 safety closure

- Unified guarded writes for Vault, CompatibilityRepair and ModelSwitch.
- Restricted Catalog roles and validated the exact backup payload used for restore.
- Added deterministic write-ownership and conflict regression tests, including
  fault injection through Windows PowerShell 5.1.
- ModelSwitch previews by default and requires explicit apply and probe consent.
  ContextKeeper requires explicit opt-in to run a saved project shell command.
- MIT License, Copyright (c) 2026 Dingling Wu. See the supported and unverified
  surfaces in the [feature support matrix](docs/FEATURE_SUPPORT_MATRIX.md).
- Private Skills and the experimental Lab remain outside this release.

### Added
- Stable entry points for health check, compatibility repair, vault, model
  switch, ContextKeeper, and session migrator.
- MIT License, Copyright (c) 2026 Dingling Wu.
- Packaging tests for entry points, branding, personal-data, and secret literals.

### Fixed
- `VaultDiagnose.bat` passed `-Diagnose` inside the quoted script path, so the
  diagnostic never ran. The switch is now passed separately.
- Catalogue fixtures had been copied from a live catalogue and carried ~92 KB of
  vendor system-prompt text. They are now generated with blank/synthetic text
  fields and validated by real `codex doctor`.

### Changed
- Rebranded user-facing names, temp-directory prefixes, ledger tool ID, and probe
  marker to AgentCRKit. No compatibility-sensitive on-disk schema changed.
- Removed personal health reports from the distribution; they remain in the
  private baseline only.

### Verification

See the [feature support matrix](docs/FEATURE_SUPPORT_MATRIX.md) and its current review evidence.

### Known limitations
- Long-context tiers above 128K are not verified.
- OMP interactive TUI is not automated.
- Experimental lab modules and the skills bundle are not part of this release.
