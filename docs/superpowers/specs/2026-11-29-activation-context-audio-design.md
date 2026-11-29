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
  never overwrite the activated one written at detection, and a 500 MB cap on non-activated context files
  (about 520 clips; accepted by the owner; activated context stays uncapped). The folder scan is cached 5 min, each approval adds a 1 MB estimate. A failed context write removes its partial file. Same `gravar_ativacoes` switch; no new setting.
- Integration: titles `contexto_*` in the Media panel as "<title> · context". No integration translations: a custom card does not receive them.
- Card (round 1 review): strings inline by `hass.language` (pt* -> Portuguese, else English); today's listing is refreshed on every load, past days cached; a failed listing is not retried for 60 s; a satellite's days are listed in parallel. Lists each satellite/day through the existing Media source, enables "Context" only when the file is listed;
  plays it through the same signed `/api/friday/recording/...` path as Play.

## Calls made without the owner
1. Context for rejected/shadow/extra clips was added (the request said "ideally"), behind the existing switch with a cap.
2. Near-misses get none (not shown in the card, most frequent clip: 147 of ~340 in 9 days).
3. 500 MB cap, a constant (no new setting). Expected rate (rejected+shadow ~160 per 9 days, ~1 MB each) fills it in about a month.
4. Day unlistable (satellite offline) -> button stays enabled and the click explains; listed and absent -> no button.
5. Labels inline in the card by `hass.language` (replaced the `common` translation keys after review).
6. Old rejected clips have no context; nothing is backfilled.
