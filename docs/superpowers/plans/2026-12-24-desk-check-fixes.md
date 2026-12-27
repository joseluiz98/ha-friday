# Desk-check fixes: design and plan

**Goal:** correct the defects that the desk checks of 22/12 and 23/12/2026 found in the code of the master branch.

**Origin:** two desk-check batteries and one validation of each finding against commit e5007b6. The validation reports are a
house document (`2026-12-22-piloto-teste-de-mesa/validacao/`, not in this repository).

**Rules for all tasks**

- One commit for each finding. The test comes first and must fail before the change.
- No new setting, no shadow mode, no rule for only one wake word, no new recorded phrase, no measured text changed.
- Required reading: `CLAUDE.md` and `docs/review-checklist.md`.
- "Owner" marks a change that a person perceives and that the owner must confirm before the PR. It has its own commit, so it
  can be removed alone.

## Pull requests

| PR | Content | Reason |
|---|---|---|
| 1. `fix/satellite-update-recovery` | Task A | It changes only the update helper. Another branch changes the same file. |
| 2. `fix/desk-check-findings` | Tasks B, C, D and the pages | One package for the rest. |

## Causes that more than one finding shares

1. **A final state is written before its work ends** (A2, A3, B4).
2. **One flag serves two events:** the end of her speech and a cut of her speech (C4, D3); a first turn and a first request (D1).
3. **A value is kept without its subject or its age** (B7, C1, C2, B9).
4. **Two programs do not share a fact:** the open turn (D2), a volume changed by hand (D4), the patience of a word (B5).

## Task A. Update of the satellite (`agents/satellite/friday-ota-apply`)

| # | Defect | Rule after the change |
|---|---|---|
| A1 | `recover` asks if its own unit runs, gets "yes" and stops. A power cut in an update leaves the satellite stuck. | Only the process that is not detached asks. |
| A2 | `rolled_back` is written before the files are back. | The state stays `activating`, stage `rollback`, until the switch is done. `recover` finishes a cut rollback. |
| A3 | A failure in the installation leaves the new system files with the old program. | A failure restores the files first and writes `failed` after that. |

## Task B. Voice learning, notices and server agent

| # | Defect | Rule after the change |
|---|---|---|
| B1 | A new enrolment clears the profile growth of all persons. | Growth starts again only for the person who recorded again. |
| B2 | "Forget voice N" keeps the windows, so the voice comes back. | The windows of that voice go too. |
| B3 | A learned voice between 0.35 and the merge limit loses its windows and stays. **Owner.** | Merge limit: the lower of `threshold + 0.10` and 0.35. |
| B4 | A failure to save leaves the new verifier in use. | All files go back to the previous ones. |
| B5 | The test of a word ignores the patience of that word. | The test uses the patience that the house uses. |
| B6 | The spoken reason shows internal parts and is cut at 200 letters. | Short reasons in plain words. The detail goes to the journal. |
| B7 | Two notices of one type become one, with the data of the last. A joined notice expires with the first. | One message with the sentence of each subject. Age counts from the last occurrence. |
| B8 | A person who uses a word without an enrolment in it can stop being heard, without a notice. **Owner.** | The result says who must teach the voice too. |
| B9 | A power cut in voice learning deletes the recording without a notice. **Owner.** | The deletion stays. The person receives the "not learned" result with the reason. |
| B10 | A manual install request holds a package that an old server built. | A request does not hold a package. |
| B11 | The card image is not built again after a refusal by an old server. | `server_older` is a wait, not an error. |
| B12 | `voice_pending` announces a voice that is already learned. `profiles_changed` does not name the room. The pause notice does not say the reason. | The notice is only for a new voice. The text names the room. The text says the reason. |

## Task C. Satellite program

| # | Defect | Rule after the change |
|---|---|---|
| C1 | A second beam lock in 30 s keeps the old noise floor. | The floor before a lock comes from the sound without a lock. A release that failed counts as a lock. |
| C2 | A mute keeps the noise floor from before it. | A mute takes its time in the window. |
| C3 | A sound that started before the close does not hold the next conversation. It closes after 4 s. | The rule of 25/11 (speech that runs counts) is valid for each conversation. |
| C4 | With music, a cut of her answer closes the conversation. A cut in a pause leaves it without a time limit. | A cut is not an end. A cut in a pause starts the usual wait. |
| C5 | A gap of 1.5 s in a reminder closes it. | A reminder waits for the end of the answer or `cerebro_fim_s`. |
| C6 | "Music ducking" off with the music low: the music waits. | The music comes back at once. |
| C7 | A listening direction that moves slowly gives no notice. **Owner.** | The comparison uses the direction last told to the owner. |
| C8 | `off_reason` stays "conversation" in a pause. | It shows the reason of the pause. |
| C9 | Short pauses do not restart the count of 15 s. The settings page says that they do. **Owner.** | A pause of `end_of_speech_pause_s` or more restarts it. |
| C10 | A conversation cancels the voice-check calibration without a notice. **Owner.** | A notice gives the reason. |

## Task D. Voice gateway

| # | Defect | Rule after the change |
|---|---|---|
| D1 | "Friday" alone uses the protection of the first request. A request opened by the word after a cut has no protection. | An empty turn does not use it. A turn opened by the word or the button always has it. |
| D2 | The answer of the brain starts while a person speaks. | It waits for the end of the open turn, 8 s at most. |
| D3 | The closing volume of a routine starts after the wrong answer. A cut leaves it waiting (**Owner**). | It counts speech that already runs. A cut applies it at once. |
| D4 | The closing volume cancels a volume that a person changed by hand. | The satellite skips it. |
| D5 | A step that does not run makes the volume change early. | Only steps that run count. |
| D6 | After a claim "only for the log", two satellites answer. | The claim opens a closed round. |
| D8 | A second failure of the voice check in a conversation gives no notice. **Owner.** | Each failure and each recovery gives one. The limit of one per hour stays. |
| D9 | A score that arrives out of order removes 1 s. | No trim while an earlier window waits. |

## Not in this package

| Item | Reason |
|---|---|
| Limit at exactly -50 dBFS, 15 s closing without an answer, satellite with an alarm, feed process without a notice, #112 items 6, 8 and 11 | Written decisions. |
| Cough before the request | The turn protocol counts it as speech. It needs a different rule. |
| The discard at 6 s removes the start of a sentence (it was D7) | The desk check of this package showed that the change had no effect with the turn protocol: the drop ends the turn of the Pi, so the audio that was kept never joins the next turn. It needs its own design. |
| Two satellites answer when the "log only" claim comes while a round is open | An existing rule and its test keep that claim out of an open round. |
| Locked beam lowers the word of the satellite by about 10 dB in a dispute | Measure first. |
| Lost listening direction without a notice; refused attempts in the recordings; word without an introduction | No effect today, or nothing for the owner to do. |
| Patience of a word in the nightly score on the VM | No effect today: that word has no score there. |

## Order

1. Tasks A, B, C and D run at the same time, each in its own branch.
2. B, C and D merge into `fix/desk-check-findings`. The pages of `docs/how-it-works/` and `docs/satellite-settings.md` change there.
3. `scripts/test-all.sh`, the final review and the desk check run on each PR.
