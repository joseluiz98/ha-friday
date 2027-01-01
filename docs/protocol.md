# F.R.I.D.A.Y. agent protocol v1

The integration talks to **agents** (the F.R.I.D.A.Y. server and each voice
satellite) over a single websocket per agent. The agent describes itself
(capabilities); Home Assistant builds entities from that description. The wire
format is JSON text frames. The reference implementation of the parsing is
`custom_components/friday/protocol.py` (pure Python, no Home Assistant imports).

## Transport

- URL: `ws://<host>:<port>/v1/ws`
- Header: `Authorization: Bearer <token>`; the agent answers `401` without it.
- Satellite: port `8701`. The token is the one Home Assistant gave at adoption (`ha_token` in
  `/etc/friday-satelite/`). Without it, the token is the local-port password from
  `/etc/friday-satelite/config.json`. While the satellite waits for adoption, it uses a random token.
- Server: port `8801`; the token is in `/srv/friday/secrets/agent_token`
  (new file, mode 600).
- Never put tokens in the repository, logs or terminal output.

## Agent to Home Assistant

### hello

Sent right after connecting.

```json
{"type":"hello","protocol":1,
 "device":{"id":"...","kind":"server|satellite","name":"...","model":"...","sw_version":"...","hw_version":"..."},
 "capabilities":[<descriptor>, ...],
 "state":{"<key>":<value>}}
```

### Descriptor

```json
{"key":"...","platform":"sensor|binary_sensor|number|switch|select|button|event|update",
 "name":"...","category":null,"icon":"...","unit":"...","device_class":"...",
 "state_class":"...","min":0,"max":10,"step":1,"mode":"...",
 "options":["..."],"event_types":["..."],"available":true,"hidden":false,"enabled_default":true}
```

- `category`: `null`, `"config"` or `"diagnostic"`.
- Absent fields mean the Home Assistant default.
- A descriptor whose `platform` is not one of the eight above is skipped (its
  key goes to `Hello.skipped`, which nothing shows); the rest of the hello is still used.
- `device.hw_version` is optional; no agent sends it today.
- `enabled_default: false` creates the entity disabled in the entity registry (the user can enable it); used for
  `wifi_ssid`, so the network name is not recorded unless asked for.
- `hidden: true` marks a protocol-only command: it is never turned into an
  entity, but Home Assistant may still send it as a command.
  The satellite agent marks its engineering settings (wake word modes and thresholds, music ducking, speech
  limits, conversation timings, and the two XVF3800 values) as `hidden`; the integration still reads their `min`/`max`/`step`/`options` and
  writes them through its settings forms and the `friday.set_setting` service.

### Entity placement

Every agent and every integration entity follows one rule (17/11/2026): the main section of a device page only
holds what a resident uses or wants to see (controls, the next timer, room climate, daily cost). Hardware, network,
versions and maintenance/infra go to `"diagnostic"`; settings go to `"config"`. The agent decides it through
`category` in the descriptor; the integration maps it to Home Assistant's `EntityCategory`.

A new key without a category must be added to the allowlist (`SATELLITE_MAIN` or `SERVER_MAIN`) in
`tests/agents/test_entity_placement.py`, otherwise CI fails; a shown (not `hidden`) descriptor outside the allowlist
must declare `diagnostic` or `config`. Entities the integration creates by itself follow the same rule (test in
`tests/integration/test_entity_placement.py`).

### Platform `update`

An OTA (firmware or software) update. Descriptor: `{"key":"<k>","platform":"update","name":"..."}`; the state under
`<k>` is an object (a missing or non-object state makes the entity `unknown`):

```json
{"installed":"v0.2.1","latest":"v0.3.0","in_progress":false,
 "title":"...","release_url":null,"summary":null}
```

`installed`/`latest` are strings or `null` (the entity is `on` when they differ); `in_progress` maps to Home
Assistant's progress flag; `summary` is the full release text (the entity attribute is cut to 255 characters, the
full text is served as release notes). Installing sends the command `ota_install` with `key=<k>`; only the latest
version can be installed (any other requested version is refused in Home Assistant). The agent may answer an error
such as `in_progress` or `no_credentials`, which is shown to the user. State changes of this platform are not
logged as `friday_change` events (they only mirror a reading).

### state

```json
{"type":"state","changes":{"<key>":<value>},"origin":"voice|button|ha|agent|system"}
```

### event

```json
{"type":"event","key":"<event descriptor key>","event_type":"...","data":{}}
```

The event `notice` is a message for the owner. `event_type` is its kind (`KINDS` in `friday_agent_core/notices.py`), and
`data` has `message` (the sentence) and `count`. The integration also fires it on the bus as `friday_notice`:
`device_id`, `device_name`, `kind`, `message`, `count` and `data` (the other keys).

- `update_urgent` (server only): an urgent message of the OTA or the System OTA that Telegram did not take, because the
  voice container is down. `data.text` is the same sentence. It does not wait for the hour between notices of a kind.

### log

```json
{"type":"log","message":"...","data":{}}
```

Becomes a logbook entry.

### capabilities

```json
{"type":"capabilities","capabilities":[<descriptor>, ...]}
```

Replaces the whole list; the integration reloads its config entry (all agents). A reconnect whose hello has another
capability list does the same.

## Home Assistant to agent

```json
{"type":"command","id":1,"name":"set","key":"...","value":...}
{"type":"command","id":2,"name":"press","key":"..."}
{"type":"command","id":3,"name":"<action>","args":{}}
```

The agent replies with the same `id`:

```json
{"type":"result","id":1,"ok":true,"data":{}}
{"type":"result","id":1,"ok":false,"error":"conversation_open"}
```

`error` is a short machine-readable code (for example `conversation_open`, or `updating` while an update installs).

## Origin `ha`

When a `set` came from Home Assistant, the agent confirms it with a `state`
message whose `origin` is `ha`. The integration re-emits nothing in that case
(no duplicate event or logbook entry).

## Command `diagnostics`

`{"type":"command","id":4,"name":"diagnostics"}` returns, in `data`, the agent's
redacted state and the tail of its logs (`logs`: unit/container to text, capped at
200 KB each; satellite also returns the redacted `config`). Secrets are masked by key
and by regex (Bearer, `PVEAPIToken=`, psk/password) and never leave the agent.

## Recordings (satellite, HTTP)

The satellite agent serves activation recordings read-only on its HTTP port (8701), all routes
requiring `Authorization: Bearer <token>` (401 otherwise). Not restricted to loopback; the
integration proxies them behind Home Assistant auth.

- `GET /v1/recordings/days` returns `{"days": ["20261103", ...]}`, newest first.
- `GET /v1/recordings?date=YYYYMMDD` returns `{"recordings": [{"name": "...", "size": 123}, ...]}`,
  newest first; a bad or missing date is 400.
- `GET /v1/recordings/{name}` returns the WAV (`audio/wav`). The name must match
  `^[A-Za-z0-9_-]+\.wav$` and resolve inside the recordings folder (`FRIDAY_SAT_RECORDINGS`,
  default: a folder in the home of the satellite user); anything else, or a missing file, is 404.
  The listing shows only names that end in `_YYYYMMDD_HHMMSS.wav`.

## Turn protocol (satellite and voice gateway, RTVI messages)

Spec `docs/superpowers/specs/2026-12-14-turn-arbiter-voice-identity-design.md`, Parts 1 and 2. The voice gateway,
not the satellite, decides when the caller's turn ends. Both sides must speak it; otherwise each side does what it did
before (Gemini's server VAD, or the satellite's own `speech_stopped` at its pause).

- **Handshake.** The satellite adds `turn_proposals: 1` to the WebRTC offer body. The gateway uses the protocol only
  when the conversation was opened by a person (not a delivery, timer or presentation conversation) and is not
  whispered; then, on client connect, it sends `{"evento": "turn_protocol", "version": 1}`. Without that message the
  satellite closes turns as before. In such a conversation Gemini's server VAD is off (the MK1 included).
- **Satellite to gateway** (client messages, all with `turn_id`, numbered per conversation from 1):
  - `speech_started {turn_id, opened_by?}`: a turn starts. `opened_by` is optional (`wake` | `green` | `follow`);
    missing, turn 1 counts as `wake` and later turns as `follow`. A higher id opens a new turn; messages with an
    older id are ignored.
  - `end_candidate {turn_id, pause_seq, silence_s, since_open_s, spoke_after_wake, forced, room}` after 0.5 s of
    silence and every 0.25 s while it lasts. `pause_seq` starts at 1 and grows by one after each `speech_resumed`.
    `forced: true` = green button. `room = {floor_dbfs: float|null, offbeam_db: float|null, music: bool}`.
  - `speech_resumed {turn_id}`: speech again inside the same turn after a candidate.
  - `speech_stopped {turn_id, fallback: true, room}`: the satellite's absolute fallback (2.0 s of silence with no
    decision; 3.0 s while the turn is still in the grace: opened by the word or the button, nothing said yet). The gateway honours it and sends no decision back.
- **Gateway to satellite** (server messages): `{"evento": "turn_decision", "turn_id": n, "decision": "end", "source": s}`,
  sent after the turn was already closed towards Gemini. `source` is one of `model`, `guardrail`, `grace_empty`,
  `gate_trim`, `gate_drop`, `gate_short`, `green`, `fail_open`, `model_off`. (`pi_fallback` is only a gateway log value: the
  Pi already closed that turn.)
- **Failed command** (gateway to satellite, from 29/12): `{"evento": "command_failed", "failed": true|false}`.
  - The gateway sends it when the result of a house command says that it failed, and again if it works when tried again.
  - The satellite then does not close after her next answer when music plays. An older satellite ignores it.
- **State of the model** (gateway to satellite, from 28/12): `{"evento": "model_ready", "ready": true|false}`.
  - The gateway sends it when the client connects, and at each change until the conversation ends.
  - Without it, the satellite takes the model as connected. An older satellite ignores it.
  - The use: [satellite-error-light.md](how-it-works/satellite-error-light.md#4-a-conversation-that-fails).
- **Sentence during a wait** (gateway to satellite, from 28/12): `{"evento": "wait_sentence"}`.
  - Meaning: what she says next fills the wait for the brain. It is not the answer.
  - The gateway sends it just before the sound, only to a satellite with `wait_sentences: 1` in the offer.
  - The satellite puts that key in each offer that has `turn_proposals`. It uses the notice for 2.0 s, then it ignores it.
  - When she says a sentence: [voice turns and identity §1.3](how-it-works/voice-turns-and-identity.md#13-sentences-while-the-brain-works).
- **Caller voice** (gateway to satellite, from 22/12): `{"evento": "caller_voice", "turn_id": n, "turn_ended": b}`.
  - Meaning: the person who opened the conversation speaks again in the turn `turn_id` (the Pi's turn id).
  - `turn_ended` is `true` when the Pi had already stopped that turn.
  - The gateway sends it one time at most for each `turn_id`. A cut turn that opens again with the same id is the same turn.
  - The gateway never sends it for the first turn. An old satellite ignores it.
  - When the gateway sends it: [voice turns and identity §3.2](how-it-works/voice-turns-and-identity.md#32-identity-of-the-caller).
  - What the satellite does with it: [direction of arrival §5](how-it-works/direction-of-arrival.md#5-release-when-the-caller-moves).
- **Pi side (satellite program).**
  - *Offer.* The offer carries `turn_proposals: 1` when a person opened the conversation (wake word or green button;
    not a delivery, timer or presentation), it is not whispered and `only_wake_word_interrupts` is on. Nothing else
    changes in the offer.
  - *Waiting for the answer.* From the offer until `turn_protocol` arrives (or until 1.0 s after the connection, for an
    old gateway) the detector already holds a pause up to the absolute limit (2.0 s), so "Friday" + a breath is not
    closed before the gateway answers. After that wait without an answer the Pi uses its end-of-speech pause setting for the rest of
    the conversation; a late `turn_protocol` still switches it to the protocol and replays the turn start. From the
    offer on, `speech_started` / `speech_stopped` carry `turn_id` (harmless to an old gateway); `end_candidate` and
    `speech_resumed` go only after `turn_protocol`. On the MK1 (no Pi-driven turns before) the answer also turns on
    `speech_started` / `speech_stopped` for the conversation.
  - *Turn ids.* A `speech_started` opens turn n+1 unless a turn is open (a repeated start keeps its id). `opened_by` is
    `wake` for the turn after the word opened the conversation or cut her answer, `green` for the turn after the button
    opened it, `follow` otherwise (an opening older than 10 s without speech does not label a later turn).
  - *`end_candidate`.* `pause_seq` counts the pauses the gateway saw: it grows by one at each `speech_resumed`, which
    the Pi sends only when a candidate of that pause went out. `since_open_s` runs from the wake-word detection (the
    button press), not from the message, for the turn the word or button opened, so the grace is measured from the
    word. `spoke_after_wake` is true once two speech frames are seen after the detection time + 0.1 s + 0.3 s (the press time
    for the button); always true in `follow` turns. `forced` is true only for the green button (see *Buttons*).
  - *Buttons* (conversations that speak the protocol; without it the green button cuts and closes after her answer, as
    before). The green button never closes the conversation. While the caller talks it sends `end_candidate` with
    `forced: true` (the current `pause_seq`, `silence_s` 0.0) and changes nothing locally: the gateway ends the turn at
    once (`source: green`) and the decision ends it on the Pi like any other, without the 1.5 s of silence the generic
    cut sends. In a quiet follow-up window it plays the start sound, reopens the mic and restarts the open wait; the
    next turn is `opened_by: green`. While she speaks it cuts her like the wake word (`parar_fala`), and the next turn
    is `opened_by: green`. While muted the green button plays the error sound, and so does the red one when idle (mute unknown at start:
    silent). The red button is unchanged: in a conversation it hangs up, also while muted. Only the Jabra (MK1) has buttons.
  - *Decision.* `turn_decision` is applied by the capture thread before the next frame: it ends the detector's speech
    and the maestro does what it does at the end of speech today (sound, light, state, reply deadline) **without
    sending `speech_stopped`**: the gateway already closed the turn, and a second stop would run its stop path twice.
    A decision for another turn, or one that arrives after the Pi's fallback already closed that speech, is dropped.
  - *Other stops.* A cut by the Pi (her answer closing the mic, the green button, the turn ceiling) still sends a
    `speech_stopped` with the turn id and the room report; only the detector's 2.0 s fallback adds `fallback: true`.
  - *Room report.* `floor_dbfs` = highest 20th-percentile noise floor sampled per frame since the word/turn start;
    `offbeam_db` = loudest of the two beams other than the locked one (10·log10 of the XVF energy; `null` without a
    fresh two-beam read, so always `null` on the MK1 and in conversations without the two-beam lock); `music` = the
    Sendspin poll said it was playing (that poll runs only where the music-tolerant wake word is enabled, all satellites
    by default; elsewhere `music` is always false).
- **Model switch and log line.** The switch file on the VM and the gateway log line of each end are in
  [voice-turns-and-identity.md](how-it-works/voice-turns-and-identity.md#1-end-of-turn) (§1 and §6).

## System OTA

The software of others on the satellites and the server (spec `docs/superpowers/specs/2026-12-23-system-ota-design.md`;
what it does is in [system-ota.md](how-it-works/system-ota.md)). It is
apart from the software update (`/v1/ota/*`), which does not change. The routes are on both ports of the server agent;
a satellite uses the HTTPS port and the pinned certificate of the OTA. Field names, limits and value checks are in
`agents/common/friday_agent_core/system_ota.py`.

The clock of a satellite is never read: every time on the wire is a number of seconds from now. A set number is
`YYYY.MM.DD` or `YYYY.MM.DD.n`, one series for all parts.

A satellite has two parts: `packages` and `python`. An absent part name means `packages`. The server is the part
`server` of the page, with no satellite route.

### Satellite routes

The bearer is the satellite's OTA token, and it must belong to the `sat_id` of the request (else `401`).

| Route | Body | Answer |
|---|---|---|
| `POST /v1/system/status` | status (JSON) | offer (JSON) |
| `PUT /v1/system/packages?sat_id=&part=` | list of the part: gzip JSON, at most 4 MB (`413`) | `{"ok": true}` |
| `GET /v1/system/file/{sha256}?sat_id=` | | the file; `404` when it is not part of the offer to this satellite |
| `POST /v1/system/report` | report (JSON) | `{"ok": true}`; `"duplicate": true` for an id that already came |

A bad body is `400`, also an unknown `part` of a list, or a part that did not start (`{"error":"part"}`). `503` means
"ask again later": the System OTA did not start, or it did not answer in 8 s. `500` for a report means that this part
cannot take it now. The satellite keeps a report until it gets `200`. After a `400` or a `500`, the later reports of
that part wait, and the reports of the other part go on. A report of a part that did not start gets `200` and is dropped.

**Status**, every 2 minutes:

```json
{"sat_id":"sat-0a1b2c","channel":"alpha","set":null,"packages_sha256":"<64 hex>","board":"xvf3800",
 "model":"Raspberry Pi 3","health":"ok","installing":false,"booted_at_boot_id":"<id>","install_requested":true,
 "parts":{"python":{"set":null,"sha256":"<64 hex>","can_back":false}}}
```

The fields `set` and `packages_sha256` are of the part `packages`. `parts.python` is there while the satellite has the
Python helper: the set in use, the hash of the library list, and if a way back exists.

`health` is `ok`, `voice_off` or a text that names the fault. `install_requested` is there only after the owner pressed
Install on the satellite's entity. It is for the set that is offered at that moment.

**Offer:**

```json
{"action":"install","part":"packages","set":"2027.01.06.1","kind":"set",
 "install":[{"name":"tool","version":"2.0","sha256":"<64 hex>","size":1234,"url":"/v1/system/file/<sha256>?sat_id=sat-0a1b2c"}],
 "remove":[],"reboot":false,"manual":false,"not_before":0,"reason":"","latest":"2027.01.06.1",
 "notes":[{"name":"tool","old":"1.0","new":"2.0","security":false}],"send":[]}
```

`part` is the part of this offer: one offer at a time. `send` names the parts whose list the VM needs now. An item of a
`python` offer also has `filename`, the name of the wheel.

`action` is `none`, `install` or `go_back`; `kind` is `set` or `bootstrap` (only the tool for the way back). `old` is
empty for a package that the satellite does not have. `reason` says why the action is `none`: `send_packages` (send the
list, then ask again), `installing`, `voice_off`, `up_to_date`, `changed` (ask again), `ota`, `plan_failed`, `blocked`,
`daily_limit`, `refused`, `auto_off`, `unhealthy`, `busy` (the other part installs or goes back). With a `go_back` it is `owner` or `fault`. With an `install` it is
empty, or `reminder` when `not_before` waits for one.

**List of the part `python`** (the gzip JSON, only when the VM asks):
`{"schema":1,"python":"3.13","platform":"aarch64","packages":{"name":"version"}}`.

**Package list** (the gzip JSON): `status` and `extended_states` (the dpkg and apt files), `sources` (file name to
text, without the `user:password@` of an address), `keyrings` (path to base64), `files` (names in the folders of our own files that no package owns).

**Report:**

```json
{"id":"<unique>","sat_id":"sat-0a1b2c","set":"2027.01.06.1","part":"packages","result":"installed",
 "stage":"health","error":""}
```

`part` is `packages` or `python`. `result` is `installed`, `went_back`, `failed` or `refused` (nothing changed; each refused try is reported). `refused` at
stage `back` with the error `cannot repack NAME` means that the installed version of this package has no way back: the
server holds NAME (`held[].reason` is `no_way_back` in the view) and closes a set without it. NAME is tried again after
7 days, and at once when a newer version fixes a severe flaw.

**A satellite of v0.6.1 or older** sends no `parts`, so it gets only `packages` offers. It ignores `part` and `send`, and asks
with `send_packages` as before.

### Page routes (Home Assistant)

The bearer is the agent token.

- `GET /v1/system/view`: `{"targets":[...],"sets":[...],"history":[...],"audit":{...},"notices":[...],
  "behind":[...],"testing":[...],"held":[...]}` (`system_ota/view.py`, `lanes.py`). States are keys; the page has the texts.
  - `targets`: one for each satellite, and one for the server (`sat_id` `"server"`, `room` null). The fields are of
    the part in the worst state. `parts` has, for each part: `part`, `set`, `state`, `proof`, `held`, `can_go_back`,
    `reason`, `blocked`.
  - `sets`, `history` and `notices` lines have `part`, except the notice `new_version`.
  - `held`: `[{"part":"<part>","name":"<name>","version":"<version>","since":<epoch>,"reason":"<text>"}]`, what is held
    and is in none of the `sets` with that version, for example a library that failed the tests. The server never has lines here.
  - `history`: `result` `installed` with `stage` `bootstrap` means that only the tool for the way back came.
  - `history` of the server: `stage` `agent` is the libraries of its control program. `agent_back` is their way back:
    `installed` means that it has the libraries of before the set, `went_back` or `failed` that it does not.
  - `sets[].state` of the server is `waiting` also for a set that went back and is not guilty: it goes in again.
  - `sets[].state` of the server is `replaced` when a newer set or a release took its place before the end of its proof.
  - `sets[].not_compared`: ids of the satellites where the test could not compare each activation word (`python`).
  - `sets[].changes[].where` (`server`): `image`, `gateway` or `agent`.
  - `behind`: `[{"part":"python","name":"<library>","reason":"<text>"}]`, the libraries that keep an old version.
  - `testing`: `[{"set":"<number>","since":<epoch>,"part":"python"}]` while the VM tests a set.
  - `notices[].kind` of the parts: `part_off` (`detail` = the name of an error, or a sentence), `held_by_fault`
    (`detail` = the sets) and
    `new_version` (`sat_id` null, `detail` = program and version).
- `POST /v1/system/action` `{"action":"promote|stop|resume|go_back","set":"<number>","sat_id":"<for go_back>",
  "part":"<optional>"}`: without `part`, the set number or `sat_id` `"server"` says it. `200` with `{"ok":true}`, or
  with `{"ok":false,"error":...}` for a refusal: `unknown_set`, `failed`, `stopped`, `cannot_go_back`, `installing`,
  `unknown_part`. `400`: `unknown_action`, `bad_request`.

The server agent also has the sensor `system_ota_status` (the worst state of all satellites and of the server: `error`,
`held`, `no_alpha`, `waiting`, `in_proof`, `current`; `error` too when the System OTA itself fails, or when two looks in
a row can read the sources of no satellite or of the server). The button `Check for updates` also reads the sources
again.

The server agent also declares the `update` entity `system` (name `System`), with the keys of the
[platform `update`](#platform-update) and `notes` (`name`, `old`, `new`, `security`, `where`). `where` is `image`,
`gateway` or `agent`; `image` with an empty `old` is the base image. `installed` and `latest` are set numbers;
`installed` is `base` when the image has no set. Its Install sends the command `ota_install` with
`key=system`, and the answer can be `nothing_to_install` or `unavailable`.
