# Activation context audio (card "Context" button) - design

## Validation (before the change, from code + a listing of the MK1)

| Recording type (card type) | Context kept before? | Naming | Length | Retention | Card could find it by |
|---|---|---|---|---|---|
| activated (`conversation`, plain `AAAAMMDD_HHMMSS.wav`) | yes (289 of 289 on the MK1) | `contexto_<clip>` | 30 s pre-roll (960044 B), no post-roll | tmpfiles 90 d on the folder | name derived from `recording` |
| activated, extra word (`<word>_...`) | no | - | - | - | - |
| rejected: verifier (`barrada_`), no voice (`sem_voz_`), patience (`*_paciencia_`) | no | - | - | - | - |
| shadow (`sombra_<word>_`) | no | - | - | - | - |
| near-miss (`quase_`, `<word>_quase_`) | no; card never shows it (no event) | - | - | - | - |

Where: `satellite/program/friday_satelite.py` wrote the context only in the "evento" branch of the Friday word.
All clips share the `gravando` mechanism, gated by `gravar_ativacoes` (per satellite).
The agent already serves/lists any `[A-Za-z0-9_-]+.wav` in the folder, so `contexto_*` needed no agent change.

## Design

- Satellite: one central place (`_gravar_com_contexto`, where every clip is finally written) also writes
  `contexto_<clip>` using the ~30 s buffer (so 1.5 s after the event too). Rules in `contexto.py`: never for near-misses,
  never overwrite the activated one written at detection, and a rolling 2 GB cap on non-activated context files (the oldest are deleted to make room; activated contexts and clips are never deleted), and no non-activated context while the filesystem has under 3 GB free (owner: SD cards hold more; MK1 57 GB / 12 GB free, MK2 29 GB / 11 GB free). Extra-word activations are uncapped. The Friday activation's context is written only at detection (the central writer skips it). A failed write removes only its own partial file. Same `gravar_ativacoes` switch; no new setting.
- Integration: titles `contexto_*` in the Media panel as "<title> · context". No integration translations: a custom card does not receive them.
- Card (round 1 review): strings inline by `hass.language` (pt* -> Portuguese, else English); today's listing is refreshed on every load, past days cached; a failed listing is not retried for 60 s; a satellite's days are listed in parallel. Lists each satellite/day through the existing Media source, enables "Context" only when the file is listed;
  plays it through the same signed `/api/friday/recording/...` path as Play.

## Calls made without the owner
1. Context for rejected/shadow/extra clips was added (the request said "ideally"), behind the existing switch with a cap.
2. Near-misses get none (not shown in the card, most frequent clip: 147 of ~340 in 9 days).
3. Rolling 2 GB cap and 3 GB floor, constants in `contexto.py` (no new setting); the owner asked for a larger cap.
7. A row younger than 60 s whose context is not listed shows the button in a dashed "pending" style; clicking says "context not ready yet"; today is re-listed ~5 s later. At most 2 day listings at once per satellite.

## Known limits
- Overlapping `_load` runs can list the same day twice (harmless).
- Days are the card's local calendar days; a clip stamped by the satellite clock near midnight in another time zone could be filed under the neighbouring day.
4. Day unlistable (satellite offline) -> button stays enabled and the click explains; listed and absent -> no button.
5. Labels inline in the card by `hass.language` (replaced the `common` translation keys after review).
6. Old rejected clips have no context; nothing is backfilled.

## Owner rule: no word is special
Every wake word follows the same rules; only the mode (active/shadow) and the result (activated/rejected) differ.
- Activation of ANY word: context written at detection by `Satelite._contexto_da_ativacao(nome)` (one helper, called by
  the Friday branch and the extra-word branch), uncapped, never evicted, no floor.
- Rejected / verifier / no-voice / patience / shadow of ANY word: central writer, rolling 2 GB cap, 3 GB floor. Classified by
  kind markers in the clip name (`sombra_`, `barrada_`, `sem_voz_`, `_paciencia_`), never by word. Near-misses: none.
- `contexto.pode_gravar` no longer recognises "Friday naming" (`_ativada`/digit heuristic) nor an "extra word" case.
- Card and Media titles key off the clip name's kind only (`quase_`, `contexto_`), identical for every word.
- Not changed, outside scope (naming/format legacy): plain `AAAAMMDD_HHMMSS.wav` is the principal word's activation name;
  `recordings.title_for` falls back to "friday" for a plain name when there are no event attributes.
