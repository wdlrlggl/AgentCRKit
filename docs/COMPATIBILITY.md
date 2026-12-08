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
Codex.

Real model evidence for this candidate covers exactly two targets:

| Target | Evidence |
|---|---|
| `codex/gpt-6.2-sol` | One real response correlated to an exact gateway `response_id`, provider `codex`. It came from a disclosed preflight mistake, so the formal R1 run was not executed. |
| `commandcode/deepseek/deepseek-v4.1-flash-fast` | R2 passed end to end through `SwitchModel`: preview, explicit apply, local Codex parse, one real response, exact provider and served-model correlation. |

Not evidenced: any other model or provider, `auto/*` route groups, alias
mappings, a reverse GPT response, and vendor-side internal model identity beyond
the gateway's served field. The automatic paid `-Probe` stays `BLOCKED`, and no
hard cost cap is verified.

`SwitchModel` returns `lkg` as a **post-switch** verified snapshot, not an undo
point. To undo a switch, take a verified backup before switching
(`CodexConfigVault.ps1 -CreateLkg`) and roll back to that directory with
`-Rollback <lkg> -Yes`. Internal `FAULT_STATE` snapshots have no rollback command.

## Agents

- **Codex:** primary target; health check, vault, switch, ContextKeeper.
- **OMP:** historical protected-mode run only; interactive TUI not verified.
- **Command Code:** only the single DeepSeek target above is evidenced. Other
  Command Code models and account-level behaviour remain unverified.
