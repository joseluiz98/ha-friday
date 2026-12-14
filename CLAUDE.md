# ha-friday: rules every change follows

- **Release number and notes:** `docs/releasing.md` is binding. For every change ask: does something disappear or get
  renamed (entity, service, event, setting, voice tool)? does she act differently? is there a step in the house outside
  the release? The answers go into `docs/release-notes/v<manifest version>.md` (`Breaking changes`,
  `Behaviour changes`, `House side`). Check with `python3 scripts/public_surface.py`.
- Nothing is edited in production; merge and tag only after the owner's OK.
- Tests: `bash scripts/test-all.sh`.
