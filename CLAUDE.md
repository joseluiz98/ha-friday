# ha-friday: rules every change follows

- **Release number and notes:** `docs/releasing.md` is binding. For every change ask: does something disappear or get
  renamed (entity, service, event, setting, voice tool)? does she act differently? is there a step in the house outside
  the release? The answers go into `docs/release-notes/next.md` (`Breaking changes`, `Behaviour changes`,
  `House side`), in the same PR. The last PR of the release gives the number. Check with `python3 scripts/public_surface.py`.
- Nothing is edited in production; merge and tag only after the owner's OK.
- **How it works:** every change to how F.R.I.D.A.Y. behaves updates its subject page in `docs/how-it-works/` in the same
  PR. Before you edit anything in `docs/how-it-works/`, invoke the skill `writing-friday-how-it-works` with the Skill tool
  and follow it. `scripts/test-all.sh` checks the pages (`scripts/check_how_it_works.py`).
- **Before you edit a voice tool, a text that the voice or the brain reads, a brain skill or a scheduled job**, invoke the
  skill `designing-for-friday` with the Skill tool. Then run `scripts/what_she_knows.sh TERM...` for the subject: it
  shows the rules the owner already taught, the paths that already do the job and the routines that use a tool.
- **Delegated work carries the obligations.** The brief of each implementer and each reviewer names
  `docs/review-checklist.md` as required reading. A reviewer answers each line of it, with the evidence.
- **Before `gh pr create` and after each change of the description:** `python3 scripts/pr_check.py --body FILE`. CI runs it too.
- Tests: `bash scripts/test-all.sh`.
