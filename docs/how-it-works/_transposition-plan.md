# Transposition plan (temporary, deleted in the last commit)

Task #14: put the docs outside the structured folders into the how-it-works standard
(skill `writing-friday-how-it-works`). Every fact that stays is checked against the code by a Sonnet subagent.

## In-scope files

| File | Audience | Decision | Where its facts go |
|---|---|---|---|
| `docs/arbitration-agc-check.md` | maintainer (test record and procedure) | **merge into a new page, then delete** | `docs/how-it-works/satellite-arbitration.md` (rule, logs, AGC verdicts as Limits, the 6 dB live test as a maintainer section and an Open item). Dropped: command dumps (amixer, lsusb, `/proc/asound`), house paths, the "attached now" state of 16/11 (obsolete: the MK2 runs the XVF3800 since 28/11). Git keeps them (ecc249b). No inbound links. |
| `docs/protocol.md` | protocol contract | **keep as a contract** (not a how-it-works subject). Fix wrong facts. Behaviour values of the turn protocol (grace, fallback limits, model switch, log line) move to `voice-turns-and-identity.md` §1; protocol.md keeps the message semantics and links. | Linked from README, `protocol.py`, `turno_protocolo.py`, tests (`#entity-placement` anchor), `.sweep-allow`. Path and headings stay. |
| `docs/releasing.md` | process rule | **keep as is** (a process rule, not how the house works). Fix only facts the code no longer supports. | Linked from `CLAUDE.md`, CI, scripts, tests. |
| `docs/satellite-settings.md` | owner and maintainer | **transpose in place.** The one place for setting keys, meanings, defaults and fallbacks (skill §0 step 3). Add the wake word threshold setting facts from `voice-turns-and-identity.md` §2. Remove history lines and the broken "evolution item 25". Keep the heading anchors that pages link to. | Linked from DoA page and published release notes. |
| `docs/notes/pipecat-gemini-version-branches.md` | maintainer (dated audit of a library) | **keep as is.** Plumbing under §0 (a compatibility override, same results for the house). Cited by `gemini_compat.py` and its test. Check the pin and the file names only. | — |

## Existing pages

| File | Changes |
|---|---|
| `how-it-works/voice-turns-and-identity.md` | Wake threshold key semantics -> settings page (link). Gets the turn log line (Logs). Quiet room defined once (Names), steps link to it. `OFFBEAM_TV_DB` open point kept in one place. "reference" -> "conversation anchor" in prose. Open items numbered with bold leads. |
| `how-it-works/direction-of-arrival.md` | `OFFBEAM_TV_DB` line becomes a link. Open items 1-3 link to the new evolution document. |
| `how-it-works/feature-names.md` | Remove the 0.25 value from the VoiceAnchor row (the value lives in the voice page). |
| `how-it-works/README.md` | Row for `satellite-arbitration.md`. Row for the settings page and the protocol contract. |
| `evolution/README.md` | DoA row points to its own new document `evolution/doa-beam-lock-rebuild.md`. |
| `evolution/learned-voice-growth.md` | No change expected (check). |
