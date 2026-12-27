# Announcements in sync on all satellites

Date: 2026-12-23. Size: project (server image, voice gateway, satellite program, one house step).
Status: approach C and the busy-satellite rule decided by the owner on 23/12; design approved by the owner on 23/12.
Extends `2026-11-20-satellite-announcements-design.md`. What this document does not name stays as it is there.
Marks: **[owner]** = decided by the owner. **[call]** = decided by the designer, for the owner to check.

## 1. Intent

An announcement for the house plays today on each satellite by itself. Each one starts when its copy arrives, so two
rooms that hear each other get an echo. The house wants to retire its other speakers for announcements. Then the
satellites are the only voice, and they must sound like one.

## 2. Goals

1. An announcement for two or more satellites starts at the same instant on all that are free. **[owner]**
2. Today's rules stay: do not disturb, alert volume, queue, chime, light, wake word cut, resend. **[owner]**
3. Music continues under the announcement, lower, and comes back.
4. When the new path fails, the announcement still plays, as today.

## 3. Non-goals

- An announcement for one satellite: no change.
- Timers, reminders, deliveries and answers of the voice: no change.
- The music player and Music Assistant: no change, also not their version.
- New settings in Home Assistant.

## 4. Anti-goals

- The same announcement twice on one satellite.
- An announcement that comes back in the middle of a conversation after the wake word cut it.
- An announcement that waits for a busy room.

## 5. Approaches

| | Approach | Trade-off |
|---|---|---|
| A | Music Assistant plays it (`play_announcement`) | In sync, already there. It does not know do not disturb, the queue, the light or the wake word cut |
| B | Our own start time, sent to each satellite | Keeps the rules. We would write clock sync and sound card timing again; the satellites' NTP was up to 6 ms off with 11 ms of jitter |
| **C [owner]** | A second Sendspin player on each satellite, only for announcements; the server is in the voice gateway | Keeps the rules, uses tested sync. One more small process on each satellite and a newer Python in the voice gateway |
| D | Our server on the music player that exists | Rejected: a player takes playback from one server at a time, so each announcement would stop the music |

## 6. Proved with a prototype (23/12)

Two satellites with different sound cards, `sendspin-cli` 1.0.1, `aiosendspin` 14.0.0:

- The owner heard one sound, without echo, in both rooms, also over music.
- Music went to 15 % during the announcement, did not stop, and came back to 100 %.
- Killing the player on one satellite stopped only that one (null output, no sound). The other played to the end. The killed player was back
  in less than 1 s and took part in the next announcement.
- The sound starts about 0.6 s after the server gets the audio.
- Player: 6 MB of RAM, 1 to 2 % of CPU.
- The locked libraries of the voice gateway plus `aiosendspin[server]` resolve on Python 3.13 and 3.14, with the same
  Pipecat.

- Pairing (null output): an unpaired player gets no role and plays nothing. After the server uses the player's token,
  it plays. The trust stays after both restart.

Not proved: the rules of §7.3 together with the real program.

## 7. Design

### 7.1 Parts

| Part | What it does |
|---|---|
| Announcement server | `aiosendspin` inside the voice gateway process. **[owner: no separate service]** It finds no players by itself and does not announce itself |
| Announcement player | A second `sendspin-cli` on each satellite. It has its own identity, port and state folder, connects to the server, and plays on the ALSA device `voice` |
| Satellite program | Decides if, when and how loud, as today. It starts the player as its child process and is its only owner **[call]** |

The program owns the player because the wake word cut must be local and immediate. The volume of the player is fixed at
full: the program sets the alert volume on the card, for both paths.

### 7.2 Flow

1. `friday.announce` arrives with its satellites. The voice gateway gets the speech from the cache or makes it.
2. If two or more of the satellites have their player connected, the request to each of those carries
   `X-Announcement-Sync: 1`. A satellite without a connected player gets today's request. If fewer than two are connected, all is as today.
3. Each satellite gets the speech file, as today, and answers:
   - `pronto` (new): free. It enters the announcement state now: alert volume, light, music lower. It waits for the stream.
   - `na_fila`, `calado`, `expirado`: as today.
4. The gateway starts when all have answered, or 1.5 s after the first `pronto`. It puts the satellites that said
   `pronto` in one new group and sends chime plus speech as one stream.
5. The stream ends. Each satellite goes back to rest.

The public answer of `friday.announce` does not change: `pronto` is reported as `vou_tocar`.

### 7.3 Rules

| Situation | Result |
|---|---|
| One satellite is in a conversation, an alarm or a delivery | The free ones play now, in sync. The busy one plays its own copy when it is free, within 5 minutes **[owner]** |
| Do not disturb | That satellite is silent. The others play |
| Wake word or button during the announcement | The program kills its player and keeps it down for 5 s, so a stream that starts late cannot speak in the conversation. The conversation opens as today. The other rooms continue |
| The player comes back while the announcement still plays | The gateway does not put it back in that group |
| The stream does not start within 4 s of `pronto` | The program kills its player and keeps it down until its own copy ends, then plays that copy with its own chime |
| The stream stops before its end | The satellite goes back to rest. It does not repeat |
| Two announcements in a row | The gateway sends the second one 1 s after the first ends (the satellite is still in the announcement until its player's end hook), so both are in sync. The service answers `na_fila` at once. The 5 minutes count from the request |
| A satellite answers late (after the start) | Its 4 s run out and it plays its own copy |
| A satellite with an older program | It ignores the header and plays at once |

A satellite plays from the stream **or** from its file, never from both: it kills the player before it opens the file
and keeps it down for the length of chime plus speech plus 1 s.

A satellite knows the start and the end from the player's documented hooks (`--hook-start`, `--hook-stop`), not from its
log text. A limit of the length of chime plus speech plus 5 s ends the state if the end never arrives.

### 7.4 Chime

The chime is in the stream, because two local chimes would not be in sync. The server installer takes
`satellite/sounds/anuncio_elevenlabs.wav` from the vault for the gateway. Without the file, the gateway does not use the
stream and logs the reason. The local copy keeps the chime of the satellite.

### 7.5 Trust

- The player accepts playback only from a paired server. Without this, any device in the network could speak in the
  house. **[call]**
- The gateway gets the pairing token and the player id through the local port of the satellite, with the password that
  exists. This also ties each player to its satellite; the name of a player is never used for this.
- The token is never logged. The gateway keeps its identity and pairings in the state folder, mode 600.

### 7.6 Python of the voice gateway

- The server image moves from Debian bookworm (Python 3.11) to trixie (Python 3.13, from Debian). **[owner: update the
  gateway]** 3.13 and not 3.14, because it needs no other source. **[call]**
- `aiosendspin[server]` enters `voice_gateway/requirements.lock`, pinned.
- This changes Chromium, ffmpeg and OpenSSH of the image too. It ships alone and first (§9).

### 7.7 Player binary

- `sendspin-cli` 1.0.1, arm64, goes in the vault with its checksum and in the satellite package, which new images also use. It ships
  with the program, beside the music player's 0.3.0, not over it: a newer music player gets a new identity in
  Music Assistant and would lose its settings.
- The binary goes back with a release that goes back.
- It and `aiosendspin` are declared in the System OTA inventory when that inventory exists.

### 7.8 Record

The announcement line in the deliveries log gets `sync`: the satellites in the stream, the start delay, and the reason
when the stream was not used. The satellite logs `stream` or `file` for each announcement.

## 8. House part (outside the repo)

The house script chooses who speaks. It gets a flag for the other speakers, off by default, and passes `device_id` for
one satellite. Its text is also a voice tool: change it with the skill `designing-for-friday`.

## 9. Delivery

1. **Server on Python 3.13.** No change of behaviour.
2. **Synced announcements.** Gateway and satellite program.
3. **House script.** Only after step 2 works on all satellites.

The alpha channel normally has one satellite, and one satellite cannot prove sync. For the promotion gate of step 2,
both satellites go to alpha. The owner is present: the test makes sound.

## 10. Tests

Automatic, without sound:
- Gateway: header only with two or more connected players; start on all answers and at 1.5 s; busy, silent, late and
  old satellites; second announcement waits; a returning player stays out; no chime file.
- Program: `pronto` in rest only; each row of §7.3; never stream and file together; the player that dies in rest starts
  again with a growing wait and never stops the program.
- A real server with two real players on the null output: same start time, one killed in the middle.

Promotion gate, with sound:
1. Both at rest: one sound, no echo.
2. Over music: lower, no stop, back to normal.
3. One in a conversation: the other plays at once; the first plays after it.
4. One in do not disturb: only the other plays.
5. Wake word during the speech: that room stops and listens; the other goes on.
6. Voice gateway restarted: the players connect again by themselves and the next announcement is in sync.

## 11. Known limits

- A satellite that was busy plays alone, not in sync.
- For 5 s after a cut, that satellite takes no part in a stream. With two satellites, an announcement in those 5 s plays from the files.
- Music goes down up to about 2 s before the chime if one satellite answers slowly.
- The last 0.3 s in the sound card can still play after a cut, as today.
- For 3 to 7 s after a gateway restart there is no stream.
- A message for one room does not wait for the queue of the house.
- A very long new text can use most of the 18 s, and then a slow satellite starts alone.

## 12. Left to the builder

Module names, how the hooks reach the program, ports, the format of the pairing route, log field names.
