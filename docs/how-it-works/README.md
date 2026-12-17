# How it works

This folder tells how F.R.I.D.A.Y. works today. Read it before you change a part.

## Rules for these documents

- Write in ASD-STE100 Simplified Technical English.
- Use short sentences: 20 words maximum for an instruction, 25 words maximum for a description.
- Use the active voice. Use one instruction in each sentence.
- Use one word for one thing. Use the names in the "Names" table of each document.
- Tell the value and the reason. Tell who decided and when (for example "owner, 15/12/2026").
- Mark each rule as **Done** (in the code) or **Planned** (decided, only the build is missing).
- An idea that the owner deferred, or that needs a test before it ships, goes to `docs/evolution/`, not to **Planned** (owner, 17/12).
- Do not put household audio, transcripts, voice vectors or secrets in these documents.
- When the code changes, change the document in the same pull request.

## Documents

| Document | Subject |
|---|---|
| [feature-names.md](feature-names.md) | Index of the names the owner gave to parts (WakeSense, VoiceAnchor, AutoVoice Learning), with links |
| [voice-turns-and-identity.md](voice-turns-and-identity.md) | End of turn, wake word threshold, speaker gate, AutoVoice Learning |
| [direction-of-arrival.md](direction-of-arrival.md) | Direction of arrival (DoA) on the MK2: wake direction, beam lock, listen direction, two-beam listening, TV direction, re-aim, logs |
| [../evolution/README.md](../evolution/README.md) | Proposed changes that are not in the code yet (for example growth of learned voices), each with its test |

Design history (specs, plans, measurements) is in `docs/superpowers/`. These documents give the result, not the history.
