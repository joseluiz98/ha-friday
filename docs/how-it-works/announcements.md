# Announcements on the satellites

This page tells how an announcement for the house plays on the satellites.
It covers the request, the speech, the common stream, the own file, the rules, the trust and the logs.

Status: after v0.5.2 (branch `feat/synced-announcements`). The English answers are in branch `feat/english-names`.
The pace fix is in branch `fix/speaking-rate-spoken`. They are not in a release. Last change: 28/12/2026.
Code: `custom_components/friday/services.py`, `agents/server/friday_server_agent/announce.py`,
`voice_gateway/anuncios.py`, `voice_gateway/announce_stream.py`, `voice_gateway/bot.py`, `voice_gateway/install.sh`,
`satellite/program/announce_player.py`, `satellite/program/friday_satelite.py`, `satellite/program/maestro.py`,
`satellite/program/porta_local.py`.
Specs: `docs/superpowers/specs/2026-11-20-satellite-announcements-design.md`,
`docs/superpowers/specs/2026-12-23-synced-announcements-design.md`.

## Names

| Name | Meaning |
|---|---|
| Announcement | A fixed text that the satellites speak one time, after a chime. |
| Gateway | The voice gateway on the VM. It makes the speech and sends the announcement. |
| Speech file | The WAV file of the text. It does not contain the chime. |
| Stream | Chime and speech as one sound that the gateway sends to two or more players at the same instant. |
| Own file | The playback by the satellite itself: its local chime, then its copy of the speech file. |
| Player | The announcement player: a second Sendspin program on each satellite. It is not the music player. |
| Ready | The answer `ready` of a satellite: it is free and it waits for the stream. |

## 1. Who speaks and how to ask

**Done.** The Home Assistant action `friday.announce` asks for an announcement.

1. Give `message`: a text of 1 to 500 characters.
2. To select satellites, give `device_id`. Without it, all satellites speak.
3. Read the answer of the action. Its key `satellites` has one value for each satellite.

The integration sends the request to the server agent, and the agent sends it to the gateway.
The action writes one line in the logbook of Home Assistant. That line shows the answer word of each satellite.
A message to another room by voice uses the same path for one satellite: [room-commands.md](room-commands.md#6-message-to-another-room).

| Answer | Meaning |
|---|---|
| `playing` | The satellite plays now. A ready satellite also has this answer. |
| `queued` | The satellite plays later. It is busy, or another announcement plays first. |
| `do_not_disturb` | Do not disturb is on. The satellite does not play it. |
| `expired` | The request is older than 5 minutes. The satellite does not play it. |
| `retrying` | No answer yet. The gateway sends it again every 15 s, for up to 5 minutes. |
| `not_supported` | The program of the satellite has no announcements. |
| `unknown_satellite` | The gateway does not know the satellite. |
| `error` | The speech or the satellite failed. |

The words are in English (owner, 26/12). The gateway asks each satellite for them with the header `X-Announcement-Answers: en`.
A satellite gives the old words to a gateway with no header. The gateway also understands the old words of an older satellite.

The gateway answers within 18 s of the request. It tries the cable address first, then the Wi-Fi address.

## 2. The speech

**Done.** The gateway makes the speech one time for all satellites. It uses the voice, the model and the pace of her speech settings.

- The pace goes in the style field of the request (`speech_metadata.style`), not in the text.
  Reason: the speech model reads the text word for word. An instruction in the text is spoken (4 of 4 announcements, 27/12).
- Measured with the model (28/12, two sentences): the fast pace takes 26% to 32% less time. The slow pace takes 87% to 93% more time.
- The gateway keeps each speech file. The same text with the same voice, model and pace uses the kept file.
- If a kept file is not there, the gateway makes the speech again and keeps it. You can delete a bad file at any time.
- The cache holds 100 files. The file that was not used for the longest time goes first.
- The speech has a limit of 15 s. After a failure, each satellite has the answer `error`.
- Each satellite gets the speech file, also when the stream carries the sound. The file is the fallback.

## 3. Stream or own file

**Done** (owner, 23/12). Two rooms that hear each other get an echo when each one starts alone. The stream starts them together.

The gateway uses the stream only when all of these are true:

- The announcement is for two or more satellites.
- Two or more of them have their player connected.
- The gateway has the chime file.

With one satellite, each satellite plays its own file, as before. So do satellites that have no connected player.

1. The gateway sends the speech file to each satellite. It marks the request for those with a connected player.
2. A free satellite answers ready. It sets the alert volume and the light, and it lowers the music. Then it waits.
3. The gateway starts when all satellites answered, or 1.5 s after the first ready answer.
4. It never waits past the 18 s of the answer.
5. It puts in the stream only the satellites whose ready answer is less than 3 s old.
6. Each satellite waits 4 s for the start. Without a start, it plays its own file.

A satellite plays from the stream or from its own file, never from both. It stops its player before it plays the file.
Measured 23/12 with a prototype and two satellites: the sound starts about 0.6 s after the server gets the audio.

The player has a fixed volume. The satellite program sets the alert volume for both paths.
The stream has the chime of the gateway. The installer of the gateway takes it from the vault.

## 4. What happens in each situation

**Done.** Do not disturb, the queue, the light and the wake word cut stay with the satellite program.

| Situation | Result |
|---|---|
| A satellite is in a conversation, an alarm or a delivery | It answers `queued`. The free satellites play now. It plays its own file when it is free, within 5 minutes of the request (owner, 23/12). |
| Do not disturb on one satellite | That satellite is silent. The others play. |
| Wake word during the announcement | The announcement stops in that room and the conversation opens. It does not come back. The other rooms continue. A muted satellite ignores the word. |
| Button during the announcement | The announcement stops in that room. No conversation opens. |
| Wake word when two or more satellites are online | [satellite-arbitration.md](satellite-arbitration.md) applies. A satellite that loses the word continues its announcement. |
| A timer ends, or a delivery arrives, during the announcement | It waits until the announcement ends. |
| A cut while the satellite waits for the stream, or plays it | The satellite stops its player for 5 s. A late stream cannot speak in the conversation. |
| A player connects again while the stream plays | The gateway does not put it back in that stream. |
| No start within 4 s of the ready answer | The satellite plays its own file. |
| The stream stops before its end | The satellite goes back to rest. It does not repeat. |
| The player does not report the end | After chime, speech and 5 s more, the satellite stops the player for 5 s and goes back to rest. |
| A second announcement for two or more players, while a stream plays | The gateway answers `queued` at once. It sends the second one 1 s after the first ends. After 5 minutes from the request, it expires. |
| The same announcement arrives again after it ended, or was cut, silenced or expired | The satellite does not play it again and does not keep its file. It answers `queued`, or `do_not_disturb` for a silenced one. |
| A satellite answers ready after the start | It waits 4 s and plays its own file. |
| A satellite answers after the 18 s | A first send that still runs keeps its mark. A later retry has no mark, and the satellite plays at once. |
| A satellite has no player (older program, or a player that does not run) | It gets the request without the mark and plays its own file at once. |
| One satellite | It plays its own file. |

## 5. The player and the trust

**Done.** The satellite program starts the player as its child and is its only owner.

- The player connects to the gateway on port 8937. The gateway does not announce itself in the network.
- The player plays only for a server that paired with it. Without this, any device in the network could speak in the house.
- The gateway gets the pairing token from the local port of the satellite, with the password of that satellite.
- The token ties the player to its satellite. The gateway does not use the name of a player for this.
- The gateway does not pair a player that no satellite reports.
- A first pairing can fail: no token, no answer or a malformed token. While the player stays connected, the gateway tries again.
- The first wait is 15 s. Each wait doubles, up to 10 minutes.
- After a request for tokens that matches no player, the next request waits 10 s. Otherwise the minimum is 2 s.
- The token is never in a log.
- The gateway keeps its identity and its pairings in a private folder of its state.
- If one of these files is damaged, the gateway keeps it as `<name>.bad`. It starts without it and pairs again.
- A new identity also removes all pairings, because a player refuses a pairing of another identity.
- If the gateway has no permission to read a file, the announcement server stays off. No file changes.
- If the player stops, the program starts it again. The wait grows from 1 s to 60 s. The program continues to work.
- The release package of the satellite carries the player. An older release has none, and the satellite plays its own file.
- If the announcement server does not start, the voice starts all the same. Announcements then use own files.

## 6. Time limits

**Done.** No state waits without an end.

| Who | Limit |
|---|---|
| Gateway, start of a stream | 8 s. |
| Gateway, one stream in turn | Length of chime and speech, plus 5 s. Then the next announcement does not wait. |
| Gateway, pause between two streams | 1 s. The satellite is in the announcement until its player reports the end. |
| Satellite, wait for the start | 4 s. |
| Satellite, wait for the end | Length of its chime and speech, plus 5 s. |
| Satellite, player stopped for an own file | Length of its chime and speech, plus 1 s. |
| Satellite, memory of ended announcements | The last 20. |
| Satellite, wait in the queue | 5 minutes from the request. |

## 7. Logs

| Log line | What it holds |
|---|---|
| Gateway `entrega:` with `"tipo": "anuncio"` | The answer of each satellite, the cache result and the field `sync`. |
| `sync` with `satellites` | The satellites of the stream, `start_delay_ms`, and `late` for those that answered ready more than 4 s before the start. |
| `sync` with `reason` | Why there is no stream (next table). |
| Gateway `entrega:` with `"tipo": "anuncio_sync"` | The `sync` field of an announcement that waited or started late. |
| Gateway `entrega:` with `"tipo": "anuncio_final"` | The last answer of a satellite after a retry or a wait. It is `not_delivered` when no answer came in time. |
| Gateway `announce:` | The server or the chime cannot be used, or a stream failed. |
| Satellite `{"anuncio": id, "audio": "stream"}` | The satellite played the stream. |
| Satellite `{"anuncio": id, "audio": "file"}` | The satellite played its own file. |
| Satellite `{"anuncio": id, "audio": "cut"}` | A wake word or the button stopped it before it sounded. |
| Satellite `{"anuncio": id, "audio": "error"}` | The own file did not play. |
| Satellite `announce_player` | The player is off, stopped, or did not start. |

| `reason` | Meaning |
|---|---|
| `off` | The announcement server does not run. |
| `one_satellite` | The announcement is for one satellite. |
| `not_connected` | Fewer than two of the players are connected. |
| `no_chime` | The gateway has no usable chime file. |
| `nobody_ready` | No satellite answered ready in time. |
| `stream_error` | The stream did not start. |
| `late` | The stream started after all ready satellites gave up. |
| `pending` | The answer left before the stream started. An `anuncio_sync` line follows. |

## 8. Known limits

**Done.** The code works as follows in these cases.

- A satellite that was busy plays alone, not in step with the others.
- After a cut, a satellite takes no part in a stream for 5 s. After an own file, for the length of the file plus 1 s.
  With two satellites, an announcement in that time uses own files and is not in step.
- For 3 to 7 s after a gateway restart, there is no stream. An announcement in that time uses own files.
- A message for one room does not wait for the queue of announcements for the house.
- A very long new text can use most of the 18 s for its speech. A slow satellite then starts alone.
- The music of a ready satellite can go down about 2 s before the chime, when another satellite answers slowly.
- With two or more satellites online, the announcement continues while the house selects the satellite. The satellite waits up to 0.3 s.
- The last 0.3 s in the sound card can play after a cut. This value is from the spec and is not measured.
- In a stream, the chime setting of a satellite has no effect.
- After the gateway address changes, restart the satellite program. The player reads the address only when the program starts.
- The gateway reads the chime file one time. After you add the file, restart the gateway.

## 9. Open items

1. **No test with sound of the final program.** The prototype of 23/12 proved the common sound, over music and with one player stopped.
   The rules of section 4 with the real program are not proved in the house.
