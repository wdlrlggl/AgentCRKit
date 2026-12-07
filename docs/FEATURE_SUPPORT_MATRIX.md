# Feature Support Matrix

Phase 0.12 acceptance uses Windows 11, Windows PowerShell 5.1, Python 3.11.9
and Codex CLI 0.174.0. The fourth independent Linux run applies to Phase 0.11 (119 discovered, 107 passed, 0 failed, 12 skipped).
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
| GPT/DeepSeek upstream route and billable Probe | BLOCKED | No verified hard bounds for upstream requests and cost. No model requests sent. Exact request/route semantics covered by synthetic tests. |
| ContextKeeper and synthetic SessionMigrator handoff | INTEGRATION_VERIFIED | Public PowerShell launchers. Saved test command requires opt-in. Handoff redaction remains heuristic. |
| Real session migration, desktop UI, OMP and context tiers | NOT_VERIFIED | No new evidence of real migration, desktop automation, interactive OMP, 256K or 1M context. |

The Windows checkout suite discovered **121** tests. **119** passed,
**0** failed, and **2** disabled live-call scripts were skipped. The private review
includes the exact release hash, test IDs, raw outputs and acceptance evidence.
