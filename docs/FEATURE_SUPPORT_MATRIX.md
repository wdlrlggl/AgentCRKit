# Feature Support Matrix

The Phase 0.10.2 release candidate uses evidence from isolated Windows PowerShell
5.1, Python 3.11, and local Codex CLI 0.174.0. Linux independent evidence from the
previous candidate is historical. The Windows/Linux Python 3.11/3.12 CI matrix
is configured for offline tests. Hosted CI and PowerShell 7 remain unverified.

| Capability | Current evidence | Scope |
|---|---|---|
| Clean installation and credential-free health check | INTEGRATION_VERIFIED | Extracted source and declared dependencies. Windows PowerShell 5.1. |
| Diagnose normal and damaged settings | INTEGRATION_VERIFIED | Synthetic config, missing Catalog, invalid provider and malformed TOML. |
| Catalog validation, LKG, repair and byte-identical rollback | INTEGRATION_VERIFIED | Real Codex local parsing in isolated homes. Writable Catalog role is `magpie-desktop-models.json`. |
| Concurrent edits, write errors and backup corruption | FAULT_INJECTION_VERIFIED | Includes all four second-review reproductions, prior regression cases and Windows PowerShell failures. No cross-process lock. |
| Model switching and explicit authorization | INTEGRATION_VERIFIED | Local config with real Codex parsing and an isolated TCP listener; live Magpie and upstream route still unverified. |
| Paid probe, real-model support | NOT_VERIFIED | CLI authorization checked. No model requests sent this phase. |
| ContextKeeper execution authorization, facts and stage checks | UNIT_VERIFIED | Saved shell commands require explicit opt-in in trusted projects. |
| Synthetic handoff output protections | UNIT_VERIFIED | Empty local output directory; manually review heuristic redaction. |
| Real session migration and desktop UI | NOT_VERIFIED | Local handoff exists. No current evidence of real migration or automation. |
| OMP and context tiers | NOT_VERIFIED | Historical non-interactive OMP and one long-context rollout only. No current OMP TUI or 256K/1M results. |

The Windows 5.1 / Python 3.11.9 run with Codex CLI 0.174.0 discovered **116**
tests. **114** passed, **0** failed, and **2** paid-call opt-ins were skipped.
The review evidence contains the per-environment logs and test IDs.
