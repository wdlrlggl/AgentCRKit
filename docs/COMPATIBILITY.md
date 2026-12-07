# Compatibility notes

Tested against **Codex CLI 0.174.0** on Windows 11, Windows PowerShell 5.1, Python
3.11.9. Other versions may differ in config validation.

## Configuration rules that matter

- Every `[model_providers.<id>]` table needs a non-empty `name`.
- `[model_providers.<id>.capabilities]` with `remote_compaction = "unsupported"`
  is accepted and is the intended setting for providers that cannot consume
  OpenAI-only compaction items.
- `model_catalog_json` points to a *schema-strict* catalogue. A minimal
  `{"models":[{"slug":…}]}` is rejected. Use a catalogue produced for the same
  Codex version, or let `CodexConfigVault.ps1` restore one from a verified LKG.
- Unknown keys fail hard in this build.

## Gateways

`SwitchModel.ps1` checks the HTTP loopback address and port configured for the
provider. It selects a model in Codex configuration and validates it through
Codex. Live gateway routing remains unverified for this candidate.

## Agents

- **Codex:** primary target; health check, vault, switch, ContextKeeper.
- **OMP:** historical protected-mode run only; interactive TUI not verified.
- **Command Code:** gateway/provider integration remains unverified for this candidate.
