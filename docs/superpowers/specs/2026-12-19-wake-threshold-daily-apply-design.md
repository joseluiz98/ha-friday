# Wake word threshold: apply the night result each day — design

Date: 19/12/2026. Status: approved by the owner (19/12). Fixes a gap of Task 11b (v0.5.0).

## Intent

The owner expects the wake word threshold to follow the room by itself (owner, 19/12).
In v0.5.0 it does not: two steps happen only during a voice learning.

1. The VM gets the verifier of a word only after a voice learning approves it. Without it, the night pass has nothing to score.
   On 19/12 the VM had no wake-rates state at all: no learning ran since v0.5.0.
2. The Pi applies the night proposal only at the start of the next voice learning (`voice-turns-and-identity.md` §2, step 7).

Thus with no new voice learning, the threshold never changes.

## Goals

- The threshold of an automatic word follows the night result within one day, with no voice learning.
- The VM always has the verifier that is installed on the Pi.
- A manual threshold never changes (as today). A voice learning works as today.

## Non-goals

- No change to the night rule (judge, 0.03 fires/h, 95% brake, 34 h of ambient).
- No new Home Assistant setting (owner rule: no new gears).

## Approaches

1. **Daily step in the satellite program (chosen).** The program owns the config, the verifier files and the notice
   `wake_threshold_changed`. Once a day it asks the agent for the night result and applies it with the same function
   that the learning uses (`verificador.escolher_limiar`). If the VM has no verifier, it uploads the installed one.
2. Agent applies through the settings path. Rejected: the settings path is the owner's hand (it sets the manual mark),
   and the agent does not know the verifier files.
3. VM pushes the threshold to the Pi. Rejected: a new path from the VM to the Pi, for one value a day.

## Design

- **When:** each day at 06:15, after the night window (01:00–05:59). If a conversation or a voice learning is open,
  try again every 30 min, until 09:30. Then wait for the next day.
- **For each automatic word** (no manual mark):
  1. Ask the agent for the result (`/v1/local/wake_rates/result`, exists).
  2. Answer "none" (the VM has no verifier): upload the installed verifier with the base model and the threshold in use
     (`/v1/local/wake_rates`, exists). The VM measures it the next night.
  3. Result present: apply it only if it belongs to the installed verifier. The upload adds `verifier_sha256` to the meta;
     the VM copies it into the result; the Pi compares it with the sha256 of its verifier file. No match: upload again.
  4. Proposal with a threshold different from the one in use: write the config (2 decimals), apply it live
     (`ao_mudar_config`), and send `wake_threshold_changed` (old, new, rate), as the learning does.
  5. Same value, no proposal, or a reason (too little room audio, no calls, not judged): change nothing.
     The "too little room audio" notice stays as today (once, sent by the Pi).
- **Safety without the learning criteria:** at a voice learning the threshold must also pass the approval criteria of
  the new voice. The daily step has no new voice. Its safety is the night brake: the threshold stays at or below the
  highest value that still wakes 95% of the calls the judge found, with the installed verifier.
- **Decision log:** the VM line keeps `applied: false`; the Pi notice tells the owner when it applies.
- **Logs:** one journal line per word each day (applied / unchanged with reason / uploaded / skipped: conversation).

## End-to-end desk test (owner, 19/12)

The owner asked for a desk test that follows one voice learning from the samples to the next morning, and that
debugs the code on the way. Two parts:

1. **Automated test** that runs the real code of each hop, with no Pi, no Docker and no paid model:
   a verifier made by the real learning code from sample clips → the Pi program upload → the satellite agent →
   the server agent routes → the night pass (`run_queued` with the real `rates` and `choose`; only the two containers
   are replaced by a canned scoring result) → the result route → the Pi daily step the next morning → the config and
   the notice. It also runs the "no verifier on the VM" and the "result of another verifier" paths.
2. **Desk-check record** (`docs/superpowers/sdd/2026-12-19-wake-threshold-daily-apply/desk-check.md`): the builder
   traces the same learning by hand, hop by hop, with the real values at each step (file, function, line, input,
   output). Each bug found on the way is fixed in this PR, with a test, and listed in the record.

## Left to the builder

- Where the daily timer lives in the program loop, and the state file for "applied today".
- Tests: unit tests of the daily step with fakes of the agent (none, mismatch, same value, new value, manual, busy).

## Docs and release

- `docs/how-it-works/voice-turns-and-identity.md` §2 (steps 2 and 7, Conditions), with the skill.
- Release notes: Behaviour changes (the threshold now follows the room each day). Version: the owner decides.
