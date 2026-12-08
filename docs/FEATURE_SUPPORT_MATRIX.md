# Feature Support Matrix

Phase 0.13 acceptance uses Windows 11, Windows PowerShell 5.1, Python 3.11.9
and Codex CLI 0.174.0. The last independent Linux run predates the current
revision and remains a historical result.
Hosted CI, Windows 10 and PowerShell 7 still need acceptance evidence for the
current revision.

| Capability | Current evidence | Scope |
|---|---|---|
| Fresh installation and credential-free health check | REAL_ENVIRONMENT_VERIFIED | Source ZIP in paths with spaces and Chinese characters, standard user, four batch launchers, missing Python and Codex checks. |
| Diagnose normal and damaged settings | INTEGRATION_VERIFIED | Missing or corrupt Catalog, malformed TOML and access via the selected Codex home. |
| Catalog validation, LKG, repair and byte-identical rollback | INTEGRATION_VERIFIED | Actual Codex parsing in isolated homes. Accepts the fixed basename or its exact in-home absolute path. |
| Concurrent edits, write errors and damaged backups | FAULT_INJECTION_VERIFIED | Includes all four R2 reproductions and real Windows PowerShell 5.1 wrapper fault tests. No cross-process lock. |
| Model switching and explicit authorization | INTEGRATION_VERIFIED | Exact Catalog readiness, locally parsed config and repeatable guarded config switches with an isolated listener. |
| Real local Magpie connectivity | REAL_ENVIRONMENT_VERIFIED | Vendor health check on the Magpie loopback listener. No model request. |
| Exact GPT and DeepSeek route acceptance | INTEGRATION_VERIFIED | One real GPT response and one real DeepSeek response, each correlated to an exact `response_id` with matching provider and served model. R1 itself was not executed; see the release report. |
| Billable Probe and broad model compatibility | BLOCKED | No verified hard cost cap, request-count bound or fallback control. The `-Probe` entry stays blocked. Other models, providers and alias mappings are not claimed. |
| ContextKeeper and synthetic SessionMigrator handoff | INTEGRATION_VERIFIED | Public PowerShell launchers. Saved test command requires opt-in. Handoff redaction remains heuristic. |
| Real session migration, desktop UI, OMP and context tiers | NOT_VERIFIED | No new evidence of real migration, desktop automation, interactive OMP, 256K or 1M context. |

Current test counts, reported separately and never summed into a single
"passed" figure:

| Run | discovered | passed | failed | skipped |
|---|---:|---:|---:|---:|
| Windows Git checkout | 125 | 125 | 0 | 0 |
| Windows clean archive | 125 | 124 | 0 | 1 |
| Windows focused fault injection | 24 | 24 | 0 | 0 |
| Linux independent (historical, Phase 0.12) | 120 | 110 | 0 | 10 |

The archive-only skip is the Git checkout file-list check. The private review
includes the exact release hash, test IDs, raw outputs and acceptance evidence.
