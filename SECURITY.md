# Security Policy

AgentCRKit diagnoses local Codex state. Applying a change requires `-Apply -Yes`.
Rollback requires `-Yes`. `-Probe` requires separate opt-in and returns
`BLOCKED` before changing configuration or sending a request. The current
transport has no verified upstream request and cost limits. ContextKeeper runs a
project's saved shell command only with `--run-tests`. Review the command and
use that option only in a project you trust.

## Local recovery data

Vault and CompatibilityRepair store private byte-for-byte copies of their
supported configuration files under `config-backups/`. These roles exclude
`auth.json`. Config and Catalog files can still contain keys, tokens, headers
and private endpoints. Keep the Codex home and backups under a user-only
filesystem account or ACL. AgentCRKit does not change Windows ACLs. Keep these
files and the model-switch ledger out of source control and uploads.

Each transaction checks the original file baseline and writes a known payload
with same-directory atomic replacement. Recovery verifies the snapshot and
restores only writes that still match the known payload. An uncertain file is
left for manual review and the operation reports a conflict. The checks cannot
lock out other processes between check and replace, and a multi-file repair
can fail partway. LKG hashes detect corruption and inconsistency. They do not
authenticate a backup against someone able to edit both payloads and manifest.

## Terminal output and sharing

Default previews list selected changes. Health reports omit raw CLI error
text and gateway URLs. Reports can include local paths and metadata.
Redaction is pattern-based and cannot identify every credential or private
value. Review every report and handoff before sharing. SessionMigrator creates
files in an empty output directory and does not send them anywhere.

## Reporting a vulnerability

Contact the maintainer privately through the repository owner profile. Include
the affected version, impact and reproduction using synthetic inputs. Avoid
including real credentials or session content. If you shared a credential,
revoke or rotate it with its provider.
