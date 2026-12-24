# Voice clip labels (Rótulos de voz)

This page tells how a person labels short voice clips, and where the labels go.

Status: after v0.5.1 (branch `feat/turn-arbiter-identity`); languages on branch `feat/page-languages`. Last change: 23/12/2026.
Code: `agents/server/friday_server_agent/labels.py`, `custom_components/friday/labels_panel.py`,
`custom_components/friday/page_titles.py`, `custom_components/friday/frontend/friday-labels.js`,
`custom_components/friday/frontend/labels-format.js`, `custom_components/friday/frontend/i18n.js`.
Spec: `docs/superpowers/specs/2026-12-14-turn-arbiter-voice-identity-design.md` (Part 8).
Plan and all choices: `docs/superpowers/plans/2026-12-14-turn-arbiter-voice-identity.md` (Tasks 16a and 16b, Progress log).

## Names

| Name | Meaning |
|---|---|
| Labels page | The Home Assistant page "Voice clip labels" (Rótulos de voz, `friday-labels`). Only administrators see it. |
| Clip | One short audio file around a voice event, as the VM keeps it. The page never shows the continuous recordings. |
| Kind | The source of a clip: `activation`, `near_miss`, `barred`, `gate` or `session` (§1). |
| Label | The four answers of one person for one clip, saved as one line on the VM. |
| Context | The 30 s of audio that the satellite keeps next to an activation or a barred clip (`contexto_<clip>.wav`). |
| Round | "Listen and score" (Escute e pontue): 10 random clips without a label, one at a time. |

## 1. Clips

**Done** (Task 16a, v0.5.0). The server agent on the VM lists the clips. It reads them where they are and does not copy them.

| Kind | Source on the VM |
|---|---|
| `activation` | The satellite uploads of each night: the wake word clips. |
| `near_miss` | The same uploads: scores near the threshold (`quase_`). |
| `barred` | The same uploads: wake words that a check refused (verifier, voice check, patience rule, shadow mode). |
| `gate` | The audio that VoiceAnchor dropped or cut. The gateway keeps it for 7 days. These clips have no satellite. |
| `session` | Guided sessions and Echo comparison sessions. The folder is empty at the start. |

- The list is newest first. The page asks for the newest 200 clips.
- A clip has an opaque id. The server never makes a path from an id. It lists the sources again and serves the file that it found.
- The server serves the audio as it is on disk. It does not convert it.
- The context files are not clips. The page plays them only from their own clip (§2).

## 2. The page

**Done** (Task 16b, v0.5.0). The page is in the Home Assistant sidebar. The owner decided that it uses the Home Assistant login (owner, 11/12).

1. Select a kind, or all kinds. The switch "only unlabelled" (só sem rótulo) shows only clips without a label. It is on at the start.
2. Play the clip. Click the waveform, or use the arrow keys, to move in the clip.
3. For an activation or a barred clip, "Listen longer (15 s)" (Ouvir mais (15 s)) plays the last 15 s of the context. "Context" (Contexto) plays all 30 s.
   The wake word is near the end of the context. The request after the word is only in the clip.
4. Answer the four questions. Each question has "Not sure" (Não sei).
5. Click "Save" (Salvar). The page then opens the next clip without a label.
   It scrolls back to the top, so the player of the new clip is in view.

The four questions:

| Question | Answers |
|---|---|
| Who spoke | Home owner (Dono da casa), Another resident (Outro morador), Visitor (Visita), TV or other device (TV ou outro aparelho), Nobody, only noise (Ninguém, só ruído), Not sure (Não sei) |
| Was it for her | Yes (Sim), No (Não), Not sure (Não sei) |
| Was the wake word said | Yes (Sim), No (Não), Not sure (Não sei) |
| Did the request arrive whole | Complete (Inteiro), Start cut off (Cortou o começo), End cut off (Cortou o final), Came with TV audio (Veio com TV junto), Not sure (Não sei) |

Rules:

- "Save" (Salvar) needs all four answers.
- A person can label a clip again. The newest line counts.
- The page sends no name. Home Assistant adds the name of the administrator who saved.
- The audio comes inside the websocket message, not from an address. A clip over 12 MB is refused.
- The page works on a phone held upright, in the light and in the dark theme.

**Done** (languages, branch `feat/page-languages`). The page has English and Brazilian Portuguese. Rule:

- The texts of the page use the language of the person who looks at it. Portuguese of any region is pt-BR. Any other language is English.
- The sidebar title uses the language of the Home Assistant system. It does not follow the person.
- A Portuguese system language gives "Rótulos de voz". Any other gives "Voice clip labels".
- When the system language changes, the sidebar title changes at once. No restart is needed.
- A change of the system language opens the page again. Answers that are not saved are lost.
- The address (`friday-labels`) and the websocket commands do not change.

## 3. "Listen and score" (Escute e pontue), round of 10

**Done** (Task 16b, v0.5.0; owner request, 17/12).

1. The VM draws 10 clips without a label, at random, from the kind of the filter.
2. The page shows one clip at a time, with its kind, date and time. It shows no file path and no satellite id.
3. "Save and next" (Salvar e próxima) is off until the four questions have an answer. It saves only on the click.
4. "Skip" (Pular) saves nothing. A skipped clip can come back in the next round.
5. After a save, and after "Skip" (Pular), the page scrolls back to the top of the next clip.
   On a phone held upright, the four questions push "Save" (Salvar) far below the player. The scroll puts the player in view again.
6. After the last clip, the page shows how many clips got a label, with "10 more" (Mais 10) and "Back" (Voltar).

- The draw is the same for all clips. A kind with more clips shows more often when the filter is "all".
- If a save fails, the clip and its answers stay on the screen with the error. The page does not scroll.
- With the setting "reduce motion" on the device, the scroll is a jump and not a slow move.

## 4. Where the labels go

**Done** (Task 16a, v0.5.0). The VM adds one line for each label to `/srv/friday/state/labels/labels.ndjson`.

- The line has the clip id, the four answers, who labelled and when. It has no audio and no text.
- The VM never changes or deletes a line.
- **Done** (owner, 18/12). The daily essentials copy (`server/essentials/essentials_backup.sh`) includes `labels.ndjson`. It copies only that file.
- Only the integration token can read clips or write labels. The token stays in Home Assistant.

## 5. Open items

1. **No part of the system reads the labels yet.** The spec says that the labels feed the measurement scripts (Part 8).
   The wake word judge, VoiceAnchor and "was it for her" do not use them in v0.5.0.
2. **The page was not seen in a browser before the alpha.** The tests check the helpers and one render. The promotion
   gate of `docs/release-notes/v0.5.0.md` has the check by eye.
