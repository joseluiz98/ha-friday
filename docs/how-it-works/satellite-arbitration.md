# Satellite arbitration

This page tells how the house selects one satellite when two or more satellites hear the same wake word.

Status: after v0.5.1. The closed round of §1 is in branch `fix/desk-check-findings`. §1.1 is in branch `fix/morning-voice-failures`. Last change: 26/12/2026.
Code: `voice_gateway/arbitration.py`, `voice_gateway/one_conversation.py`, `voice_gateway/canal_casa.py`, `satellite/program/arbitragem.py`,
`satellite/program/friday_satelite.py` (`_voz_dbfs`), `satellite/program/detectores.py` (`rms_dbfs`).
Spec: house document `2026-11-16-satellite-arbitration-design.md` (not in this repository).

## Names

| Name | Meaning |
|---|---|
| Claim | The message that a satellite sends to the VM when it wants to act on a wake word (`/wake_claim`). |
| Round | The time in which the VM collects the claims of one wake word. |
| Voice level | `voice_dbfs`. The RMS level of the last 12 audio chunks (0.96 s) before the wake word decision, in dBFS. Silence or an error gives −120. |
| Offset | A number of dB that the VM adds to the voice level of one satellite. Field `offset_db` in the log. |
| Adjusted level | Voice level + offset. |
| Takeover | A late claim that is much louder takes the conversation from the satellite that won. |
| Same activation | The 1.5 s after a round opens. A claim in this time is for the same wake word as the round. |
| Repeat | A second claim, in the same activation, from a satellite that is already in the round. |

## 1. Who answers

**Done** (since v0.3.7). The satellite with the loudest adjusted level answers. No setting turns it off.

1. A satellite hears the wake word. It sends a claim only if other satellites are online (presence seen in the last 30 s).
   Alone, it acts at once and sends the claim with `record_only`.
   If the VM sees other satellites online, this claim makes a closed round. A later claim for the same word is then late.
2. The VM opens a round of **0.25 s**. The round closes early when every online satellite has sent a claim.
3. The VM selects the highest adjusted level.
   Satellites less than **1 dB** below it are a tie. Among them, the highest wake word score wins.
4. The winner acts on the word. The other satellites drop it. They play no sound, and the light goes back to idle.
5. A claim that comes after the round, but within 1.5 s, gets `late` and is dropped.
   If it is **6 dB** or more louder (adjusted), it takes the conversation over (`takeover`).
6. A repeat gets the answer that satellite already has, at once (`same_activation`).
   The winner gets `go`. A satellite that lost gets `lost`. After a takeover, the new winner gets `go`.
   A repeat opens no round and never takes the conversation over.

Rules:

- One rule for all satellites. The VM has no rule for one model.
- The satellite waits **0.3 s** for the answer of the VM.
  If the VM does not answer, or answers with an error, the satellite acts on the word (fail open).
- **Reason:** one satellite can send two claims for one word, for example when two beams detect it.
  Before 20/12/2026 the second claim opened a round with only that satellite in it.
  The round gave it `go` while the other satellite answered. Two conversations opened.
  Measured 20/12: the MK2 repeated 0.24 s after it lost to the MK1.
- A word that the satellite would not act on sends no claim: muted, test or voice learning state, a word in shadow mode.
- If the state of the satellite changed during the wait (a button, a timer, mute), it drops the word (`stale`).

### 1.1 One person, one conversation

**Done in the code.** The wake word on a second satellite ends the conversation that is open on the first one.

1. A person opens a conversation on a satellite, with the wake word or the button.
2. The VM looks for conversations that a person opened on other satellites.
3. From that moment, such a conversation takes no new request. A sentence that already started goes to its end.
4. With no work in progress, it ends after 2 s. It plays no sound.
5. Work in progress ends first: her speech, a tool, or a request to the brain.
   Then the conversation ends after 4 s with no new work.
6. If "Friday" cuts her answer there, the person is back. That conversation goes on, and the other one ends by the same rule.

- Reason: a satellite with an open microphone does not look for the wake word. It sends no claim, so it never loses a round.
- Measured, 17/11 to 26/12: 76 pairs of conversations overlapped. In almost all, the same person had called again on the other satellite.
  The first satellite then answered the room, or did the request a second time.
- Conversations that she opens (a reminder, a timer, a message, the presentation) do not end and do not end others.

Limits:

- Two persons who speak to two satellites at the same time: the second wake word ends the conversation of the first person.
  The gateway cannot tell them apart, because the MK1 has no VoiceAnchor. The 76 pairs show no clear case of this.
- Until the first conversation ends, its light tells that it listens, but it does not take requests.
- A request that waits for the VoiceAnchor check at that moment can be lost.
- A false wake word on one satellite ends a conversation on the other one.

## 2. Offsets

**Done in the code. Not active:** the VM has no offsets file (checked 18/12), so every offset is 0 dB.

- The VM reads the offsets from `/srv/friday/state/arbitration/offsets.json` (`{"<satellite>": dB}`) every 60 s.
- A missing file, or a satellite that is not in the file, gives 0 dB. The VM does not check a range.
- To set the offsets, a person says "Friday" about 10 times from each spot, with all satellites in place.
  The method is in §5.7 of the arbitration spec.

## 3. What the voice level measures

**Done.** The voice level is linear only if the capture chain has no automatic gain (AGC).
AGC makes a near and a far satellite equal, so the selection would be random.

- Software: the Pi does not change the gain before `_voz_dbfs`. The wake word detector gets the same audio.
- MK2 (XMOS XVF3800): the Pi reads channel 1 (the ASR output) for the wake word, the speech detector and the voice level.
  The XMOS documentation says that channel 1 does not go through the AGC. Channel 0 has the AGC.
  [direction-of-arrival.md §2.2](direction-of-arrival.md#22-channel-of-the-conversation-audio) tells which channel goes to the model.
- MK1 (Jabra Speak 410): the Jabra has a closed processor. It has no AGC control, and Jabra does not say if it applies AGC.

Limits:

- MK1 measured with AGC (18/12). The MK2 verdict still comes from the documentation only. Results: [agc-linearity-test.md](../evolution/agc-linearity-test.md).
- The XVF3800 selects and moves its ASR beam by itself. Thus the level can change a little with the direction of the voice.

## 4. Logs

| Log | What it holds |
|---|---|
| `/srv/friday/state/arbitration/YYYY-MM-DD.ndjson` (VM, one file each day, house time) | One line for each round: `reason` (`alone`, `record_only`, `best`, `only_one_heard`, `error`) and `candidates`. Each candidate has `sid`, `wake_word`, `score`, `voice_dbfs`, `offset_db`, `busy`. Other lines: `round_opened`, `late_claim`, `takeover`, `repeat_claim` (`sid`, `winner`, `verdict`, `delay_ms`, `score`, `voice_dbfs`). A repeat has no round line of its own. |
| Pi journal, `"evento": "palavra"` | `voice_dbfs` in `valor`. Only for a word that the Pi acts on. |
| Pi journal, `{"arbitration": ...}` | `pending` (a claim is open), `stale`, or the verdict (`lost` with its reason). |

The simulated satellite (`tools/satellite_sim`) writes its claims to the same log. Stop it before a test.

## 5. Open items

1. **The linearity test is in progress.** It was a merge gate of arbitration (16/11). Arbitration shipped in v0.3.7 without it.
   18/12: the MK1 has AGC. The MK2 must run again. Method with no paid model and results: [agc-linearity-test.md](../evolution/agc-linearity-test.md).
   The procedure below opens conversations. The method of that document does not. The test needs the owner in the room and the owner's OK, because each play opens a paid conversation.
   Procedure:
   1. Make two files from one recording of "Friday": the original, and a copy at −6.0 dB (`sox in.wav lo.wav vol -6dB`).
   2. Unmute the satellite. A muted satellite acts on no word, so it gives no samples.
   3. On the Jabra, read the capture volume step (`amixer -c USB sget Headset`). Do not change it during the test.
   4. Play the files from a separate speaker, about 1 m from the satellite. Turn off all sound effects of that speaker.
      Do not use the speaker of the satellite: the Jabra cancels its own sound.
   5. Measure the room level with no speech. The program holds the microphone, so stop `friday-satelite` first (owner's OK).
      Record 5 s, start the service again, and use `rms_dbfs` on the recording.
   6. Play the two files in turns, at least 5 valid plays each. Let each conversation close before the next play.
   7. Read `voice_dbfs` from the arbitration log (§4). Gap = median (original) − median (−6 dB).

   The run is valid only if:

   - the median of the −6 dB file is 10 dB or more above the room level;
   - each file has 5 or more valid plays;
   - the spread (maximum − minimum) of each file is 4 dB or less.

   An invalid run is not a pass and not a fail. Repeat it (a quieter room, or a louder speaker).

   | Gap | Result | Action |
   |---|---|---|
   | 4.5 dB or more | Linear | The rule of §1 stays. |
   | Below 4.5 dB | AGC | The wake word score becomes the main rule, for all satellites. |
   | One model passes, one fails | Mixed | Use the wake word score for all satellites until both pass. |

   Write the final result (model, date, numbers) in this item.
2. **No offsets are set (§2).** The selection uses the raw voice level.
