# Phase 0 discoveries (Codex 0.174.0)

These were found by running the real `codex doctor` against isolated homes during
this phase. They matter for users and for the fixtures.

1. **Provider tables require `name`.** A `[model_providers.<id>]` table without a
   non-empty `name` fails with `provider name must not be empty`. The earlier
   RC1.1 fixture omitted it, which real Codex rejects (the unit tests mocked
   validation, so this was not observed).
2. **`capabilities` is accepted** (with `remote_compaction = "unsupported"`) once
   the provider has a `name`. Both `remote_compaction` and `remote-compaction`
   spellings load; the code uses the snake_case form.
3. **`model_catalog_json` is schema-strict.** A minimal `{"models":[{"slug":…}]}`
   is rejected. `codex exec` reports the first missing field
   (`display_name`, then `supported_reasoning_levels` as object presets, then
   more), which is the fastest way to identify drift. The repository's catalogue
   fixture captures the current schema's *shape* and authors all text itself:
   blank `base_instructions`, empty `model_messages`, synthetic description,
   hash and identifiers. The generator was a private development script and is
   not shipped; the resulting fixture is verified with real `codex doctor`.
   **Correction:** an earlier fixture build
   had copied the vendor system prompt into `base_instructions` and
   `model_messages`; that copy was removed in Phase 0.9.
4. **Unknown keys fail hard.** This build rejects e.g. `profile = "default"` in
   config. `--strict-config` makes this explicit.
5. **Unit tests had mocked validation.** `test_config_repair_v2` patches
   `doctor_config_parse`, so it could not catch invalid fixtures. This release
   adds `tests/test_fixture_reality.py`, which runs the real `codex doctor`
   against an isolated `CODEX_HOME` and fails if the fixture drifts.
6. **`VaultDiagnose.bat` was broken upstream.** It passed `-Diagnose` inside the
   quoted script path, so the switch was ignored. Fixed in this release; covered
   by `tests/test_release_layout.py`.

Nothing here was changed by guessing: each item was reproduced with a temporary
`CODEX_HOME`, and no real user configuration was modified.
