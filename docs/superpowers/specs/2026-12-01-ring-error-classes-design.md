# Satellite error feedback: transient vs persistent, same triggers on every board (01/12/2026)

Status: DRAFT, waiting for the owner on "Open decisions". No code yet.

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
| transient | error beep (turn failed, any cause) | program | the `erro` sound | after 2 s |
| persistent | no network | netwatch -> program | failing for 2 min | network back, or netwatch state stale |
| persistent | F.R.I.D.A.Y. server unreachable | agent `ServerWatch` | 3 failed checks, 60 s apart | first successful check |

## Server-unreachable condition
- Own flag in `RingState` (like `update_pending`), not the `externo` layer: OTA's `ring: off` must not clear it,
  and clearing it must not clear `updating` / `setup`.
- Dedicated local command (on/off). `ServerWatch` re-sends the current value on every check (level, not edge), so an
  agent or program restart converges within 60 s. The spoken `no_server` stays once per outage.
- `ring: error` stops being an external state (the preview stays). The 10 s external hold is removed.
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

## Open decisions (owner)
1. Priority of persistent errors. Proposed: the `net_error` tier (conversation, alarm and OTA lights win; it beats
   do-not-disturb). Today the external `error` also covers listening and speaking.
2. One light for both persistent causes (network, server). Proposed: one.
3. Transient on both boards for 2 s. Jabra pattern: HID `0x10` (2 solid + 1 blinking), same as its persistent one;
   only the duration tells them apart. Proposed: accept.

## Tests
`ServerWatch` has none today: entry, exit, re-assert, program refusing. Ring: every error case runs against both
drivers with the same expectations on the resolved state; only the writes differ.

## Merge gate (live, alpha, MK1 first, then MK2)
Server unreachable > 3 min: both light and stay lit. Server back: both clear within ~1 min. One failed turn: both
flash ~2 s. Jabra muted by button during an outage: mic stays muted.
