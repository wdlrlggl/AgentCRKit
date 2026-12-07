# Security Policy

## Scope

AgentCRKit reads and, only on explicit confirmation, writes Codex configuration
files. It never handles your model credentials, never uploads data, and never
edits session history. The relevant threats are therefore local: accidental
config clobbering, leaking secrets into logs or backups, and unsafe repair.

## Design guarantees

- Diagnosis is read-only. Configuration writes require `-Apply -Yes`; the model
  switch previews by default and needs `-Apply -Yes`; rollback needs `-Yes`.
- Proposed configs are validated with the installed `codex doctor --json` in a
  temporary `CODEX_HOME` before any real write.
- Writes are preceded by a hash re-check and followed by verification where the
  platform allows it. A detected concurrent writer aborts the operation. These
  checks narrow, but cannot fully eliminate, race windows between check and
  replace.
- Backups (`VERIFIED_LKG` and `FAULT_STATE`) never include `auth.json`.
- Config snapshots and previews can still contain inline credentials; they are
  local, private files and must not be shared or uploaded.
- Session handoff redacts likely credentials and lists historical commands as
  non-executable evidence.
- No network calls during diagnosis. `-Probe` is opt-in and makes one real model
  call that may cost money.

## Reporting a vulnerability

Do not open a public issue for a security problem. Report it privately to the
maintainer (see the repository owner profile) and include:

- affected component and version;
- reproduction steps using synthetic data only;
- impact assessment.

Please do not include real API keys, tokens, or personal session content in a
report. Redact secrets; describe their location and type instead.

## Supported versions

| Version | Status |
|---|---|
| 0.1.0-rc.1 | Release candidate; fixes accepted |

## If a secret was exposed

If you believe a credential was written to disk or shared, rotate it with the
provider immediately. AgentCRKit will not rotate or revoke credentials for you.
