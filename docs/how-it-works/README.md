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
- Write a page or section only for a part that changes what the house does. A part that changes what a person or a
  maintainer must do also counts (owner, 17/12).
  Helpers, refactors, test tools, one-off scripts and internal plumbing go to code comments, specs or nowhere.
- Write each fact in one page only. The other pages link to it (owner, 17/12).
- Do not put household audio, transcripts, voice vectors or secrets in these documents.
- When the code changes, change the document in the same pull request.

## Documents

| Document | Subject |
|---|---|
| [feature-names.md](feature-names.md) | Index of the names the owner gave to parts (WakeSense, VoiceAnchor, AutoVoice Learning), with links |
| [voice-turns-and-identity.md](voice-turns-and-identity.md) | End of turn, wake word threshold, VoiceAnchor, conversation anchor, identity of the caller, AutoVoice Learning |
| [direction-of-arrival.md](direction-of-arrival.md) | Direction of arrival (DoA) on the MK2: wake direction, beam lock, room floor during a lock, release when the caller moves, listen direction, two-beam listening, TV direction, re-aim, logs |
| [satellite-arbitration.md](satellite-arbitration.md) | Which satellite answers when two hear the wake word: the rule, offsets, the voice level and automatic gain, the linearity test, logs |
| [satellite-error-light.md](satellite-error-light.md) | The error light of a satellite: its causes, its look on each board, and the light without the satellite program |
| [satellite-hardware.md](satellite-hardware.md) | Satellite hardware on the Raspberry Pi 3: the wake word models in LiteRT, the verifier without scikit-learn, memory priority, network checks, the USB audio of the XVF3800 and its watchdog, the sensors of hardware problems, a change of microphone, measurements and logs |
| [voice-clip-labels.md](voice-clip-labels.md) | The Voice clip labels page: clips, the four questions, the round of 10, where the labels go, languages |
| [satellite-music.md](satellite-music.md) | Music on a satellite: the audio path, the fixed player identity, finding the player, the settings copy and restore, the wake word with music |
| [reminders.md](reminders.md) | Reminders: how one is made, listed, changed and cancelled by voice or by the brain, spoken times, which satellite rings, what happens at its time, what Home Assistant shows, logs |
| [room-commands.md](room-commands.md) | Commands for another room: how a room is found, volume, timers, do not disturb, the whole house, messages, taught routines |
| [lists.md](lists.md) | Lists by voice: which lists, reading in parts of 5, how an item is found, each change, logs |
| [announcements.md](announcements.md) | Announcements on the satellites: who asks, the speech and its cache, the common stream or the own file, the rule for each situation, the player and the trust, time limits, logs |
| [something-new.md](something-new.md) | The short playful text of the good morning: writing at night, the checks, telling, no repetition, logs |
| [wake-word-models.md](wake-word-models.md) | How a new wake word model is made: diagnosis, collection, labels, cycle, Kaggle run, proof, installation, models in use |
| [../evolution/README.md](../evolution/README.md) | Proposed changes that are not in the code yet (for example growth of learned voices), each with its test |
| [system-ota.md](system-ota.md) | System OTA: updates of the software that is not ours (system packages, Python libraries, server), sets, tests, proof, failures, the page |
| [costs.md](costs.md) | Model costs (Gemini and Claude): where a cost comes from, what the report and Home Assistant show |

Two documents outside this folder are also binding:

- [../satellite-settings.md](../satellite-settings.md): the one place for each satellite setting (key, meaning, default, fallback).
- [../protocol.md](../protocol.md): the messages between Home Assistant, the agents, the satellite and the voice gateway.

Design history (specs, plans, measurements) is in `docs/superpowers/`. These documents give the result, not the history.
