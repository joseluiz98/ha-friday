# Dropped audio counts as silence

Date: 2026-12-06. Size: small change on both sides (voice gateway and satellite program). Status: approved by the owner on 06/12.

## Intent

On 06/12 a conversation on the MK2 (`voz-20261206-222402`, TV on) stayed open for 234 s and ended only when the owner
pressed mute. The voice gate dropped about 30 TV segments, so Gemini heard almost none of it, but the verdict never
reached the satellite: its silence timers saw speech, and the TV never paused for 8 s.

Owner: audio the gate drops must behave as silence, as in a quiet room, with no new parameter or setting.

## Non-goals

- No change to what the gate accepts or drops, to the threshold, or to the first turn after the wake word.
- No change to brain-pending, tool, timer, delivery or voice-learning deadlines.
- The beam lock failure of the same conversation (`lock_failed`) is a separate matter.

## Approaches

| Way | Trade-off |
|---|---|
| A. The bot ends the conversation after N s of drops only | Adds a number; needs a satellite change anyway (today's `encerrar` is ignored while the TV talks) |
| **B. The bot tells the satellite each verdict; a dropped segment is undone** | Chosen (owner): same timers as a quiet room, no new number |
| C. Turn `speech_max_s` back on | Misses TV with pauses and cuts long dictation |

## Design

### Gateway: four notices to the satellite

| Notice | When |
|---|---|
| `accepted` | the gate starts forwarding a segment (`forwarded`, `forwarded_first_no_match`, `fail_open`) |
| `short` | a follow-up too short to judge is forwarded (`forwarded_short`) |
| `ended` | the gate trims an accepted segment while the satellite's turn is still open |
| `dropped` | a segment is dropped |

Each notice says whether the satellite's turn it judges had already ended (`turn_ended`). A turn the gateway closes by
force because the next one began sends no notice: that is not a judgement of the voice.

### Satellite: the silence deadline

The satellite remembers the deadline that applies from the last thing that was not dropped, using the existing settings themselves:

- her answer ended: `continuacao_s` (default 5 s), closes as `silencio`;
- accepted speech ended (`ended`, or the satellite's own end of speech): `espera_resposta_s` (default 8 s), closes as `calada`.

Owner (06/12): these are the same settings in practice, never copies of their values. The satellite stores only when
the quiet began; the duration is read from the live setting each time the deadline is applied, so a change made in
Home Assistant takes effect here exactly as it does for a quiet room.

Rules:

1. `dropped`: that deadline is restored, replacing whatever the dropped sound armed. If it has passed, close now.
2. The deadline expires while someone is speaking: do not discard it; the next notice decides. A caller's follow-up is
   never closed before its verdict.
3. `accepted`: the deadline is cleared; everything behaves as today until that speech ends.
4. `short`: the first one since the last accepted speech or answer of hers renews the deadline (`espera_resposta_s`). Later ones count
   as `dropped`, so TV fragments cannot renew it in a row.
5. A notice about a turn that had already ended, arriving while someone is speaking, restores the deadline but never
   closes the conversation nor counts as accepting the speech running now.
6. A reopen inside the same connection, and the end of a tool, start a new quiet: nothing earlier can close them.
7. These rules apply only to conversations opened by the wake word or the button, the same for every wake word.

Compatibility: an old satellite ignores the notices; an old gateway sends none. Both behave as today. With the voice
gate off, nothing changes. No setting is added.

### Accepted costs (owner)

- A follow-up of the caller that the gate does not recognise closes the conversation, as if nothing had been said
  (Gemini does not hear it today either). The wake word opens a new conversation, whose first
  turn is never dropped. (A reopen inside the same connection is judged as a follow-up, as before this change.)
- After one `short` fragment from the TV, a caller's "yes" closes with the conversation unless she starts answering
  before the deadline.
- Not covered: a first turn the gate does not recognise goes live unfiltered until the satellite's end of turn.

## First test: the incident itself (mandatory, before any product code is judged)

### Audio and its limits

Kept outside git, on the VM: `/srv/friday/state/voice-gate/fixtures/20261206-222402` (copied from the gate's 7-day
store and from the satellite's activation clips; 33 WAVs).

- 31 files, 148 s: what the gate dropped or trimmed, between 22:24:38 and 22:27:36.
- Missing: the request itself (22:24:03 to 22:24:11, forwarded), the forwarded part of the 22:24:56 segment, the audio
  between the satellite's turns, and everything after the mute.
- The activation clips end at 22:24:03: they show the wake word, not the request.

The replay therefore uses real audio from the end of her answer on, which is where this change acts. Everything before
it enters as logged events.

### The replay

A script that drives the real gate (`PortaoDeVoz` with the real scorer and the satellite's profiles) and the real
satellite state machine (`maestro`) on one virtual clock:

- inputs: the satellite journal events at their real times, her answer and brain events, and the WAVs fed as follow-up
  segments at their logged times;
- profile refinement, audio storage and logging are stubbed: the replay writes nothing;
- each verdict is compared with the logged one; if a rescore disagrees (profile or threshold moved), the logged scores
  are used and the difference is reported;
- it reads the fixture folder from the VM and is skipped when the folder is absent (CI).

Pass criteria, in this order:

1. On current `master` it reproduces the failure: still open until the mute, then `sem_resposta` at about 22:27:56.
2. With the change it closes as `silencio` at about 22:24:44 (the first drop after her answer).

A replay that does not meet (1) proves nothing about (2).

### Expected trace

| Time | Logged on 06/12 | Today | With the change |
|---|---|---|---|
| 22:24:11 | request forwarded (score up to 0.77), brain pending | waits | same |
| 22:24:20 | TV speech starts, mic closed | waits | same |
| 22:24:38 | her answer ends | 5 s deadline, TV speech holds it | deadline 22:24:43 |
| 22:24:43 | TV speaking | deadline consumed | kept, waiting for the verdict |
| 22:24:44 | `dropped` (best 0.35, threshold 0.40) | nothing | **closes, `silencio`** |
| 22:24:56 | TV passes the gate once (`trimmed`) | reaches Gemini | does not happen |
| 22:26:56 | Gemini 1008, reconnect | happens | does not happen |
| 22:27:56 | closed after the mute | 234 s | 42 s |

Worst case from the same data: had that false accept come before the first drop, `ended` at 22:24:56 would arm 8 s
(22:25:04) and the next drop (22:25:08) would close. One false accept costs about 12 s, not the whole conversation.

## Other tests

Unit tests, no audio, on both sides: the trace above as events; a caller's follow-up accepted after the deadline
expired while speaking; one `short` renews and a second does not; brain pending and delivery conversations unchanged;
no notices at all behaves as today.

## Left to the builder

Notice field names, where the replay script lives, and how the gate exposes its first forward.

## Open

Which release carries this (the unreleased 0.4.12 or the next one): owner's call.
