# ha-friday: rules every change follows

- **Release number and notes:** `docs/releasing.md` is binding. For every change ask: does something disappear or get
  renamed (entity, service, event, setting, voice tool)? does she act differently? is there a step in the house outside
  the release? The answers go into `docs/release-notes/v<manifest version>.md` (`Breaking changes`,
  `Behaviour changes`, `House side`). Check with `python3 scripts/public_surface.py`.
- Nothing is edited in production; merge and tag only after the owner's OK.
- **How it works:** every change to how F.R.I.D.A.Y. behaves updates its subject page in `docs/how-it-works/` in the same
  PR. Before you edit anything in `docs/how-it-works/`, invoke the skill `writing-friday-how-it-works` with the Skill tool
  and follow it. `scripts/test-all.sh` checks the pages (`scripts/check_how_it_works.py`).
- Tests: `bash scripts/test-all.sh`.
