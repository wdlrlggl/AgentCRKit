# Changelog

## 0.1.0-rc.1 — 2026-12-07

Initial public release candidate under the AgentCRKit name. Functionality is
carried over from the project's earlier RC1.1 / RC1.2 line and re-verified in
this repository.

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

### Verified
- `python -m unittest discover -s tests`: 90 tests, all passing, 2 skipped in a
  git checkout (3 in a plain folder copy)
  (the skipped tests require explicit opt-in for paid model calls).
- Clean install from a git file list: 72/72, and vault create → repair →
  rollback with byte-identical restore.
- Real `codex doctor` accepts the synthetic fixture (3 integration tests).

### Known limitations
- Long-context tiers above 128K are not verified.
- OMP interactive TUI is not automated.
- Experimental lab modules and the skills bundle are not part of this release.
