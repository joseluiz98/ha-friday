# Review checklist

The author answers these questions before the PR. The reviewer answers them again, with evidence (file and line, or the
command and its result). "Looks fine" is not an answer. A plan or a brief that does not name a point does not remove it.

Why this file exists: on 22/12/2026 four PRs passed the tests and two reviews, and still broke rules that were already
written. The reviewers compared the code with the plan only, and the plan did not carry the rules.

## 1. What she already knows (a change in a tool or in a text that the models read)

Run `scripts/what_she_knows.sh TERM...` with the subject in Portuguese and in English. Its output stays out of the repo.

1. **Taught rules.** Does a rule of the owner apply to this subject? The new path must keep it, in code and with a test.
   A nightly run picks the rules that the voice reads, so a rule that is there today can be absent tomorrow.
   Before you say who keeps a rule today, look at what really happened (conversation records), not only at the text.
2. **One path for each job.** Does another text give the same job to another tool or to the brain? Change that text and
   the prompt that writes it (`server/cataloger/lucid_prompt.md` writes a new one each night).
3. **Taught routines.** Does a routine use a tool that changes its name, its values or its result?
4. **The brain.** Must the brain know about the change? The fact goes in its `AGENTS.md` (House side), not only in a skill.

## 2. Words that were measured

`voice_gateway/test_measured_texts.py` fails when a measured text changes. Restore the text, or measure the new one
(a paid run needs the owner's OK), or get the owner's decision. Do not write only a new sha256.

## 3. The description of the PR and the release notes

`python3 scripts/pr_check.py --body FILE` checks the sections, the gate, the page status and the house data.
It also checks that `docs/release-notes/next.md` has the notes of the change (`docs/releasing.md`). It cannot check the meaning, so read these points:

1. **Promotion gate.** Each item tells what to do and, after `Pass:`, where to look and what counts.
2. **House side.** Only steps outside the release. Name each voice tool that disappears, also a tool that comes from
   Home Assistant: `tool <name>: no taught routine uses it`.
3. **Known limits.** Write what was not proved.

## 4. Tests

1. A test uses the real module, not a copy of it. A copy stays green when the original changes.
2. Names in test data are invented. Do not copy a name from the house.
3. A new third-party item (package, library, binary, model, firmware) is in `agents/common/friday_agent_core/third_party.json` with its mode, test and way back.
