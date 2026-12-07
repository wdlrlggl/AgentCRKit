# Contributing

Thanks for helping improve AgentCRKit.

## Ground rules

- Never commit real credentials, `auth.json`, session logs, database files,
  personal paths, or third-party content you cannot redistribute.
- Use synthetic fixtures. All tests must run in temporary directories.
- Diagnosis stays read-only; any new write path needs preview, backup, hash
  checks, and a safe rollback that never overwrites another writer.
- Do not claim a capability without a reproducible test. Use the statuses
  `VERIFIED`, `PARTIALLY_VERIFIED`, `EXPERIMENTAL`, `NOT_VERIFIED`, `UNSUPPORTED`,
  `FAILED`.
- Keep changes focused; this project does not accept large refactors unrelated to
  a bug or a documented feature.

## Development

```powershell
python -m unittest discover -s tests -v
```

The suite uses only the Python standard library and creates its own temporary
`CODEX_HOME`. Historical live-call scripts have been replaced by a guard test. A new live
integration test must use an isolated credential, verify independently enforced
upstream request and cost bounds, and require separate owner consent.

## Pull requests

1. Describe the problem and the evidence (logs with secrets redacted).
2. State which feature-matrix rows change and why.
3. Confirm `python -m unittest discover -s tests` passes.
4. Keep the PR free of generated caches (`__pycache__`, `*.pyc`).

## License

Contributions are accepted under the project license once finalized. Until then,
do not submit code you cannot license under the eventual MIT terms.
