# Troubleshooting

## `codex doctor` says `config.load: fail` / "provider name must not be empty"

Codex 0.174 requires a non-empty `name` in every `[model_providers.<id>]` table.
Add `name = "<id>"`. AgentCRKit's vault repairs the fields it knows about; it does
not invent provider tables.

## `invalid data` with a `model_catalog_json` entry

The catalog file must match the running Codex schema, not just `{"models": [...]}`.
Each model needs at least `slug`, `display_name`, and `supported_reasoning_levels`
as objects (`{"effort": "low", "description": "..."}`), plus the other fields the
version expects. Copy a known-good catalog from the same Codex version instead of
hand-writing one. `codex exec` prints the exact missing field.

## `os error 2` / catalog path missing

The referenced catalog file was deleted. Run `.\CodexConfigVault.ps1 -Diagnose`,
then `-Repair` (preview) and `-Repair -Apply -Yes` to restore from a verified LKG.

## HTTP 400: "compaction … only supported for OpenAI-routed models"

The custom provider lacks `[model_providers.<id>.capabilities]` with
`remote_compaction = "unsupported"`. Use `CodexCompatibilityRepair.ps1` (preview
first). Do not retry the same request in a loop.

## HTTP 429: insufficient credits

Provider quota, not a configuration error. Switch provider or top up; do not
"repair" the config for this.

## Config keeps being rewritten

A gateway (e.g. Magpie) rewrites `config.toml` on model refresh. Check
`config.toml` SHA changes, then re-run `-Diagnose` and restore from LKG. Avoid
applying while the gateway is migrating threads.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success / no blockers |
| 1 | Warnings / review needed |
| 2 | Failure / refused (validation, no LKG, permissions) |
| 3 | Python or dependency missing |
