# Feature names

Status: 27/12/2026. This document is an index. It gives the names that the owner gave to parts of F.R.I.D.A.Y.
Each row points to the document that tells how the part works.

Rules:

- Use these names in documents, release notes and conversations with the owner.
- Do not use these names in texts that the voice model reads. The person hears one assistant, not its parts.
- Code, logs and entities keep their old names. Rename them only when the owner asks.
- When the owner gives a new name, add a row here in the same pull request.

## Names

| Name | What it does (one tweet maximum) | Where it runs | Detailed document |
|---|---|---|---|
| **WakeSense** | It is the second check after the wake word. It compares the wake word voice with the voices that the satellite knows. It decides if the wake opens a conversation, with [one exception for music](satellite-music.md#5-the-voice-and-the-wake-word-with-music). | Pi (satellite) | [voice-turns-and-identity.md, Names](voice-turns-and-identity.md#names). No detailed document yet. |
| **VoiceAnchor** | During an open conversation, it lets speech reach the assistant only if the voice is a person of the house or the person who called. TV and other voices stay out. | VM | [voice-turns-and-identity.md, section 3](voice-turns-and-identity.md#3-voiceanchor-vm) |
| VoiceAnchor: house profiles | It is the first way to pass VoiceAnchor. The speech must match a voice profile from guided enrolment at the gate threshold. | VM | [voice-turns-and-identity.md, section 3](voice-turns-and-identity.md#3-voiceanchor-vm) |
| VoiceAnchor: conversation anchor | It is the second way to pass VoiceAnchor. It keeps the voice of the first request in memory. Later speech of that same voice passes, also if the person has no profile. It is not kept after the conversation. | VM | [voice-turns-and-identity.md, section 3.1](voice-turns-and-identity.md#31-conversation-anchor) |
| **AutoVoice Learning** | It is all automatic learning of voices. It makes the profiles of known people better with time. It also learns the voices of people with no enrolment (learned voices). | VM | [voice-turns-and-identity.md, section 4](voice-turns-and-identity.md#4-autovoice-learning) |
| **System OTA** (short: sOTA) | It updates the software that we use and do not write. Alpha satellites get each update first, and a failure goes back. It also updates the server. | VM and Pi (satellite) | [system-ota.md](system-ota.md) |

## Old names

| Old name | Use now | Changed |
|---|---|---|
| VoiceGate | VoiceAnchor | Owner, 16/12/2026. VoiceAnchor also has the conversation anchor. |
| Speaker gate (in code and in older documents) | VoiceAnchor | Owner, 16/12/2026. The code name `voice_gate` stays. |
| Conversation reference (in code and in older documents) | VoiceAnchor: conversation anchor | Owner, 16/12/2026. |
