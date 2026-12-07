# Compatibility notes

Tested against **Codex CLI 0.174.0** on Windows 11, Windows PowerShell 5.1, Python
3.11.9. Other versions may differences in config validation.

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

AgentCRKit does not modify a gateway. It expects the gateway to be running when
`SwitchModel.ps1` is used (default `127.0.0.1:3425`) and requires its `magpie`
CLI on `PATH` or in `%LOCALAPPDATA%\Programs\magpie`.

## Agents

- **Codex:** primary target; health check, vault, switch, ContextKeeper.
- **OMP:** historical protected-mode run only; interactive TUI not verified.
- **Command Code:** supported only through your gateway/provider; not shipped and
  not affiliated.
