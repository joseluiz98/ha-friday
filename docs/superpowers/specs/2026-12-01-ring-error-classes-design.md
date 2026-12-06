# Satellite error feedback: transient vs persistent, same triggers on every board (01/12/2026)

Status: owner decisions taken on 01/12. Plan: `docs/superpowers/plans/2026-12-01-ring-error-classes.md`.

## Evidence (server maintenance, VM down 30/11 19:55:43 - 23:33:39)
Both satellites (v0.4.7) got `play_phrases no_server` + `ring` from the agent (MK2 19:58:17, MK1 19:58:24).
`ServerWatch` has no recovery trigger, and the ring *driver* decided how long the error lasted:
- Jabra (`ERRO_MOMENTANEO = False`): never expires. Still lit on 01/12, until a manual `ring: off`.
- XVF3800 (`ERRO_MOMENTANEO = True`): gone after 10 s, with the server still down for 3.5 h.

## Rules
1. Two error classes, both defined in the shared ring layer:
   - **Transient** (something failed once): shown for a fixed time, then the ring returns to what it showed.
   - **Persistent** (something is broken until it is fixed): a named condition with one owner, an explicit entry
     and an explicit exit. No timer.
2. Expiry exists only in the transient class and only in shared code.
3. A driver only renders. It never decides whether, when or for how long an error shows.

| Class | Condition | Owner | Entry | Exit |
|---|---|---|---|---|
| transient | error beep (turn failed, any cause) | program | the `erro` sound | after 5 s |
| persistent | no network | netwatch -> program | failing for 2 min | network back, or netwatch state stale |
| persistent | F.R.I.D.A.Y. server unreachable | agent `ServerWatch` | 3 failed checks, 60 s apart | first successful check |

## Server-unreachable condition
- Own flag in `RingState` (like `update_pending`), not the `externo` layer: OTA's `ring: off` must not clear it,
  and clearing it must not clear `updating` / `setup`.
- Dedicated local command (on/off). `ServerWatch` re-sends the current value on every check (level, not edge), so an
  agent or program restart converges within 60 s. The spoken `no_server` stays once per outage.
- `ring: error` stops being a held external state (the preview stays). From an older agent it is treated as one
  transient error. The 10 s external hold is removed.
- Mixed versions (rollback): an old program rejects the new command; the agent logs it and carries on.

## Parity audit (v0.4.7)
| Path | Jabra | XVF3800 | Verdict |
|---|---|---|---|
| external `error` lifetime | forever | 10 s | fix (rule 2) |
| `flash_error` (error beep) | no-op | 2 s red | fix (same trigger; render 2 s) |
| `net_error` | persistent | persistent | ok |
| hardware (button) mute | maestro drops every light (`_filtrar`) | lights + mute LEDs | fix: the constraint belongs in the driver |
| external / pending writes while button-muted | bypass `_filtrar`, written without the mute bit | n/a | fix. From code, not tested: may unmute the Jabra mic (a light write unmuted it, measured 06/10) |
| volume bar | drawn by the Jabra itself | drawn by the ring | render only, ok |
| countdown, preview, pointer, DND pulse, think spinner | per hardware | per hardware | render only, ok |

## Owner decisions (01/12)
1. Priority: persistent errors sit in the `net_error` tier (conversation, alarm and OTA lights win; they beat
   do-not-disturb). The transient error keeps today's high tier (below alarm and updating).
2. One light for both persistent causes.
3. Transient lasts 5 s on both boards. The time is one shared constant.
4. XVF3800: red at 20%, pulsing like the do-not-disturb light does.
   - Pulse = do-not-disturb mechanism, as installed on the MK2 (v0.4.7): 2 s of the breathing effect, slow speed,
     full color; between pulses a fixed ring at the low level.
   - Persistent: pulse, then fixed 20% for 30 s, repeating.
   - Transient: one pulse on entry, then fixed 20% for the remaining 3 s.
5. The ring preview is adjusted to show both behaviors in full.

## Rendering
| | Transient (5 s) | Persistent |
|---|---|---|
| XVF3800 | 2 s pulse, 3 s fixed 20% | 2 s pulse, 30 s fixed 20%, repeat |
| Jabra | HID `0x10` for 5 s | HID `0x10` until cleared |
| XVF3800 muted | static frame: 20% red + mute LEDs, no pulse (as do-not-disturb) | same |
| Jabra muted by button | nothing is written; the composed light is drawn when the mute ends | same |

6. One pulse peak, 80%, for do-not-disturb and errors. The do-not-disturb pulse drops from 100% to 80% (its fixed
   level stays 25%; the error one stays 20%). One shared constant, `PULSE_PEAK`.
06/12 (owner): the error light's fixed level goes from 20% to 25%, the same as do-not-disturb (items 4 to 6 and the
table above keep the 01/12 figure).

7. The Jabra transient keeps `0x10`, which looks like an open conversation: not ideal, but it makes the owner go look.

## Choices made while writing (owner may veto in the plan review)
- The persistent cycle starts with a pulse every time it takes the ring (entry, or back after a conversation, a
  volume arc or a transient). So it can be seen at once, also in the preview.
- A new error beep during a transient restarts its 5 s and its pulse.
- As today, the transient covers the listening light: a new request made within the 5 s shows red until they end.

## Tests
`tests/agents/test_satellite_server_watch.py` covers speaking once per outage; it gains exit and re-assert. Ring:
every error case runs against both drivers with the same expectations on timing; only the writes differ.

## Merge gate (promotion gate: alpha on MK1, MK2 after promotion)
Server unreachable > 3 min: the light stays lit. Server back: it clears within ~1 min. One failed turn: ~5 s.
Jabra muted by button during an outage: mic stays muted. MK2: same triggers; the owner judges the contrast.
