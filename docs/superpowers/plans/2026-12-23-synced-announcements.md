# Synced Announcements Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A house announcement starts at the same instant on every free satellite, with today's rules unchanged.

**Architecture:** The voice gateway hosts an `aiosendspin` server. Each satellite program owns a second `sendspin-cli` as a child process, on the ALSA device `voice`. The gateway sends the speech file as today with a new header; free satellites answer `pronto` and wait for the common stream; without a stream they play their own file.

**Tech Stack:** Python 3.13, aiosendspin 14.0.0, sendspin-cli 1.0.1 (sendspin-cpp 0.10.0), aiohttp, unittest.

**Spec:** `docs/superpowers/specs/2026-12-23-synced-announcements-design.md` (read it with this plan). Extends `2026-11-20-satellite-announcements-design.md`. The house step has its own spec, outside the repo.

**Deliveries:** PR 1 = Task 1. PR 2 = Tasks 2 to 8. House step = Task 9. A delivery is merged only when the one before works in the house. PR 2 may be built before that, on a branch from PR 1.

## Global Constraints

- Read `CLAUDE.md`, `docs/review-checklist.md` and `docs/releasing.md` before the first edit. Every reviewer answers the checklist.
- Branch from a freshly fetched `origin/master`, in a worktree. Never edit production. Merge, tag and any test with sound only with the owner's OK.
- The repo is public: no names, addresses, tokens or phrases of the house. Test data uses `sat-0a1b2c` and `192.0.2.x`.
- Release notes: a PR does not write `docs/release-notes/` nor change the manifest version (`docs/releasing.md`, "Every PR and the next release"). Its text goes in the PR description, from `.github/pull_request_template.md`.
- Both PRs touch `server/image/`: each promotion gate has the two items of "Heavy release" in `docs/releasing.md`.
- Never log or print the pairing token, the identity key or a satellite password.
- Versions: `aiosendspin[server]==14.0.0`, `sendspin-cli` 1.0.1 arm64. The music player stays at 0.3.0 and its files are not touched.
- Values: start window 1.5 s after the first `pronto`; a `pronto` older than 3.0 s does not join; satellite wait 4.0 s; player stays down 5.0 s after a cut; end limit = chime + speech + 5 s; maximum age 300 s; first answer within 18 s; gateway port 8937; player port 8948.
- `friday.announce` keeps its public answers: `vou_tocar`, `na_fila`, `calado`, `expirado`, `reenviando`, `sem_suporte`, `sem_satelite`, `erro`.
- No new Home Assistant setting or entity.
- Two satellites or more use the stream. One satellite is exactly as today.
- Existing files keep their language (Portuguese names in `anuncios.py`, `maestro.py`). New files are in English.
- Tests: gateway `cd voice_gateway && python3 -m unittest -q <module>`; program `cd satellite/program && TMPDIR=$(mktemp -d) python3 -m unittest -q <module>`; agents `bash scripts/test.sh tests/agents/<file>`. Everything: `bash scripts/test-all.sh`.

## Review Focus

1. A satellite answers `pronto` and the gateway dies before the stream: it plays its own file after 4 s, with the music back to normal afterwards. (Task 5)
2. The wake word cuts the announcement after `pronto` and before the stream starts: a player that reconnects at once would join the group, and the speech would come out in the conversation. The player stays down 5 s. (Tasks 4 and 5)
3. A satellite reinstalled with a new card has a new player identity under the same satellite id: it pairs again and the old identity is forgotten. (Task 3)
4. The new server packs an older release for a satellite that goes back: the package is still made. (Task 6)
5. The stream arrives just after the 4 s ran out: the speech is heard once, not twice. The player stays down while the file plays. (Task 5)

## File Structure

| File | Responsibility |
|---|---|
| `server/image/Dockerfile`, `voice_gateway/requirements.lock` | Python 3.13, then `aiosendspin` |
| `voice_gateway/announce_stream.py` (new) | Sendspin server: identity, pairing, player-to-satellite map, one stream to chosen satellites |
| `voice_gateway/anuncios.py` | Decides stream or file, start window, order of announcements |
| `voice_gateway/bot.py` | Starts and stops the server; real IO |
| `voice_gateway/install.sh`, `ota/` | Brings the chime from the vault |
| `satellite/program/announce_player.py` (new) | The child process: install, start, kill, start and end events, token |
| `satellite/program/maestro.py` | New answer `pronto` and action `anuncio_esperar` |
| `satellite/program/friday_satelite.py`, `porta_local.py` | Wiring, header, `GET /announce_player` |
| `agents/server/.../provisioning.py`, `ota/packages.py`, `vault/manifest.json` | The binary in the satellite package |

---

### Task 1: Voice gateway on Python 3.13 (PR 1)

**Files:**
- Modify: `server/image/Dockerfile`, `voice_gateway/requirements.lock`, `scripts/test-all.sh`
- Test: `server/image/test_python_version.sh`

**Interfaces:**
- Produces: image with `/opt/pc/bin/python` 3.13; `FRIDAY_TEST_IMAGE` in `scripts/test-all.sh` (default: the image of the running container).

- [ ] **Step 1: Write the failing test** `server/image/test_python_version.sh`: exits 1 unless the Dockerfile has the line `FROM node:24-trixie-slim` and no `bookworm`, and the lock has `audioop-lts==0.2.2`.
- [ ] **Step 2:** `bash server/image/test_python_version.sh`. Expected: exit 1.
- [ ] **Step 3: Implement.** Base `node:24-trixie-slim` (Debian's Python 3.13). In the lock add `audioop-lts==0.2.2` in alphabetical order; no other version changes. After the `pip install` layer add `RUN /opt/pc/bin/python -c "import sys; assert sys.version_info[:2] == (3, 13)"`. In `test-all.sh` the gateway step uses `${FRIDAY_TEST_IMAGE:-<docker inspect as today>}`.
- [ ] **Step 4: Build on the VM without switching.** Copy the tree to a scratch folder, put the lock beside the Dockerfile, `sudo docker build -t friday:py313-test .`. Expected: success, including the turn-model layer.
- [ ] **Step 5: Compare libraries.** `/opt/pc/bin/pip freeze` in the running image and in the new one. Expected difference: only `audioop-lts`. Any other difference: pin it in the lock and build again.
- [ ] **Step 6: Run** `FRIDAY_TEST_IMAGE=friday:py313-test bash scripts/test-all.sh`. Expected: `ALL GREEN`. In the new image also run `openclaw --version`, `mcporter --version`, `ffmpeg -version`, `chromium --version`, `ssh -V`. Expected: each prints a version.
- [ ] **Step 7: Commit** `build(image): voice gateway on Python 3.13 (Debian trixie)`.
- [ ] **Step 8: PR.** Fill the template of the description. Promotion gate: the two heavy release items, a conversation on each satellite, a question to the brain, a Telegram voice note, an announcement, RAM of the bot within 10 % of the value before. Run `python3 scripts/pr_check.py --body FILE`, then open the PR as ready. Stop: merge is the owner's.

---

### Task 2: `aiosendspin` in the image and in CI

**Files:**
- Modify: `server/image/Dockerfile`, `voice_gateway/requirements.lock`, the tests workflow in `.github/workflows/` (gateway job)
- Test: `server/image/test_python_version.sh`

**Interfaces:**
- Produces: `import aiosendspin` in the image and in the gateway CI job.

- [ ] **Step 1:** Extend the test: the Dockerfile installs `"aiosendspin[server]==14.0.0"`, and the lock has `aiosendspin==14.0.0`, `cpace==0.1.0`, `mashumaro==3.23`, `noiseprotocol==0.3.1`, `zeroconf==0.154.1`. Run it. Expected: exit 1.
- [ ] **Step 2:** Add the package to the same `pip install -c` line and the five pins to the lock. In the CI job add `"aiosendspin[server]==14.0.0"` to its `pip install`.
- [ ] **Step 3:** Run the test (exit 0), build `friday:announce-test` on the VM as in Task 1, compare `pip freeze` with Task 1's image. Expected: only the five packages above are new.
- [ ] **Step 4: Commit** `build(image): aiosendspin 14 for the voice gateway`.

---

### Task 3: The announcement server

**Files:**
- Create: `voice_gateway/announce_stream.py`
- Test: `voice_gateway/test_announce_stream.py`

**Interfaces:**
- Produces:

```python
class AnnounceStream:
    def __init__(self, state_dir: str, host: str, port: int = 8937,
                 fetch_player: Callable[[], Awaitable[dict[str, str]]] = ...): ...
        # fetch_player() -> {satellite id: pairing token} of the satellites that answered now
    async def start(self) -> None
    async def close(self) -> None
    def connected(self) -> set[str]                          # satellite ids with a paired, connected player
    async def play(self, sids: list[str], pcm: bytes) -> "Playback"   # 48 kHz stereo S16LE; raises StreamError

@dataclass
class Playback:
    satellites: list[str]
    start_delay_ms: int
    done: asyncio.Task        # ends after the last sample plus 0.7 s; never raises

class StreamError(Exception): ...
```

- State in `state_dir` (0700): `identity.key` (0600), `pairings.json` (0600, `FileServerPairingStore`), `players.json` (0600, `{client_id: satellite id}`).

Tests use a real server on `127.0.0.1` with a free port and `aiosendspin.client.SendspinClient` players in the same process (role `player@v1`, unpaired access off, `connect(url)`). The client needs `Identity.generate()`, an in-memory client pairing store that holds a `PairingPsk` made by the test, and a `ClientHelloPlayerSupport` with PCM 48 kHz, 16 bit, 2 channels; the token is `encode_psk_token(PSKPairingToken(client_id, pairing_psk))`. No audio device.

- [ ] **Step 1: Write the failing tests**

```python
async def test_unknown_player_gets_no_role_and_is_not_connected(self): ...      # fetch_player returns {} -> connected() == set()
async def test_player_with_a_known_token_is_paired_and_mapped(self): ...        # connected() == {"sat-0a1b2c"} within 5 s
async def test_pairing_and_map_survive_a_restart_without_fetching_again(self):  # second server, same state_dir, fetch_player raises
async def test_new_identity_for_the_same_satellite_replaces_the_old_one(self):  # players.json holds one entry for the satellite
async def test_play_starts_both_players_at_the_same_timestamp(self):            # first chunk timestamps are equal
async def test_play_leaves_out_a_player_that_was_not_chosen(self): ...
async def test_a_player_killed_in_the_middle_does_not_stop_the_other(self): ... # the other receives all samples
async def test_a_player_that_reconnects_during_the_playback_gets_no_audio(self): ...
async def test_play_with_a_player_gone_plays_on_the_rest(self): ...             # satellites == ["sat-0d1e2f"]
async def test_play_with_nobody_raises_stream_error(self): ...
async def test_state_files_are_private_and_the_token_is_never_logged(self): ... # modes 0600; assertLogs text has no token
```

- [ ] **Step 2:** `python3 -m unittest -q test_announce_stream`. Expected: FAIL, no module.
- [ ] **Step 3: Implement.** Facts proved with the prototype:
  - `SendspinServer(loop, identity, "friday-announcements", pairing_store=store)`, then `start_server(port=port, host=host, advertise_addresses=[], discover_clients=False)`. The empty list means that the server does not announce itself in the network; the package logs one warning about it.
  - Identity: `Identity.generate()`, `.private_bytes`, `Identity.from_private_bytes`.
  - On `ClientConnectedEvent`, if the client id is not in the map, call `fetch_player`, decode each token with `aiosendspin.noise.decode_psk_token` (`.client_id`, `.pairing_psk`), and for the one with this client id run `server.initiate_pairing(client_id, PairingAttempt(method=PairMethod.PAIRING_PSK, pairing_psk=..., client_id=...))` with a 20 s limit. The roles arrive up to 1.5 s later. No match: log the satellite count only, try again at the next connection.
  - A client counts as connected when it is in the map, `is_connected`, and one of its `active_roles` has `role_id == "player@v1"`.
  - `play`: take the first client's group, remove members that were not chosen, add the chosen ones, `start_stream()`, then `prepare_audio` and `commit_audio` in 100 ms pieces. `start_delay_ms` is the first commit's timestamp minus `server.clock.now_us()` before it. `play` returns after the first commit. `stream/end` drops what is still buffered, so `done` waits for the last sample plus 0.7 s and then calls `group.stop()`.
  - A client whose link dies stays in its group, and gets the rest of the stream when it returns (the library never reads `disconnect_behaviour`). Remove it on the disconnect event, and check again when it connects during a playback.
- [ ] **Step 4:** Run the tests. Expected: PASS, in less than 60 s.
- [ ] **Step 5: Commit** `feat(gateway): announcement stream server with paired players`.

---

### Task 4: The gateway chooses the stream

**Files:**
- Modify: `voice_gateway/anuncios.py`, `voice_gateway/bot.py` (`DepsAnuncio`, `registrar_rotas`, `__main__`), `voice_gateway/install.sh`, `ota/components.sh`, `ota/release.json`
- Test: `voice_gateway/test_anuncios.py`, `voice_gateway/test_announce_wiring.py` (new), the existing tests of `install.sh` and `components.sh`

**Interfaces:**
- Consumes: `AnnounceStream`, `Playback`, `StreamError` (Task 3); satellite answer `pronto` (Task 5); `GET /announce_player` (Task 5).
- Produces: request header `X-Announcement-Sync: 1`; `DepsAnuncio.enviar(ip, senha, anuncio_id, wav, idade_s, sync=False)`; `deps.stream` (`AnnounceStream | None`); `deps.campainha() -> bytes | None` (PCM 48 kHz stereo); log field `sync` = `{"satellites": [...], "start_delay_ms": n}` or `{"reason": "one_satellite" | "not_connected" | "no_chime" | "nobody_ready" | "stream_error" | "off"}`.

- [ ] **Step 1: Write the failing tests** in `test_anuncios.py`. Extend the fake `Deps`: `enviar` gets `sync=False` and records it; a `FakeStream` with `connected()` and `play()` that records its calls and gives a `done` task the test controls. `deps.stream = None` keeps every existing test as it is.

```python
async def test_two_ready_satellites_get_one_stream_with_chime_then_speech(self): # play called once: pcm == chime + speech; both "vou_tocar"
async def test_header_goes_only_to_connected_players(self): ...                  # three satellites, two connected: the third gets sync False
async def test_ready_answer_older_than_3_s_does_not_join(self): ...              # the fake clock moves 3.1 s before the start -> left out
async def test_one_satellite_never_uses_the_header(self): ...                    # sync False, play not called, reason "one_satellite"
async def test_only_one_player_connected_uses_todays_path(self): ...             # sync False for both, reason "not_connected"
async def test_busy_satellite_does_not_delay_the_free_one(self): ...             # answers pronto + na_fila -> play(["sat-0a1b2c"]) at once
async def test_silent_satellite_is_left_out(self): ...                           # pronto + calado
async def test_slow_satellite_is_left_out_1_5_s_after_the_first_ready(self): ... # janela_s = 0.05 in the test; the late "pronto" is reported "vou_tocar"
async def test_old_satellite_answers_vou_tocar_and_the_other_streams(self): ...
async def test_nobody_ready_does_not_play(self): ...                             # reason "nobody_ready"
async def test_stream_error_keeps_the_answers(self): ...                         # "vou_tocar" for both, reason "stream_error"
async def test_no_chime_uses_todays_path(self): ...                              # reason "no_chime"
async def test_second_announcement_waits_for_the_first(self): ...                # second returns "na_fila" for both at once; its enviar runs only after done
async def test_waiting_announcement_older_than_300_s_expires(self): ...          # no enviar; anuncio_final "expirado"
async def test_resend_never_uses_the_header(self): ...                           # _reenviar -> sync False
async def test_age_of_a_waiting_announcement_counts_from_the_request(self): ...  # X-Announcement-Age == seconds waited
```

- [ ] **Step 2:** Run the module. Expected: the new tests FAIL, the old ones PASS.
- [ ] **Step 3: Implement in `anuncios.py`.**
  - Constants `JANELA_INICIO_S = 1.5`, `ORDEM_MAX_S = 300.0`.
  - Use the stream when `deps.stream` is set, two or more of the ids are in `connected()`, and there is a chime. The header goes only to the satellites in `connected()`; the others would wait 4 s for nothing.
  - Start at the earlier of: every first attempt finished, or 1.5 s after the first `pronto`. Join only satellites that said `pronto` by then and less than 3.0 s ago.
  - `_resposta_valida("pronto")` is `vou_tocar`.
  - One module-level lock covers a streamed announcement from its first send to its `done`. A streamed announcement that finds the lock taken returns `na_fila` for all and waits in `_em_curso`. The speech is made before the wait.
  - If the lock holder's `play` fails, release the lock at once.
- [ ] **Step 4:** Run the module. Expected: PASS.
- [ ] **Step 5: Write the failing wiring tests** in `test_announce_wiring.py` with the real `bot.py` helpers, as `test_rooms_wiring.py` does:

```python
def test_missing_library_leaves_the_stream_off_and_the_gateway_starts(self): ...   # import error -> stream None, one warning
async def test_port_in_use_leaves_the_stream_off(self): ...
async def test_fetch_player_asks_each_satellite_with_its_password(self): ...       # GET /announce_player; 404, timeout -> absent from the dict
def test_chime_is_read_once_and_must_be_48k_stereo_16_bit(self): ...               # wrong format -> None and one warning
def test_install_fetches_the_chime_from_the_vault(self): ...                       # in the style of the existing installer tests
```

- [ ] **Step 6: Implement the wiring.** Import `announce_stream` inside a function, so a gateway on an older image still starts. Create the stream with the state folder `/srv/friday/state/announce-stream` and the host `FRIDAY_VM_IP`; start and close it in the app's lifespan (combine with the existing `app.router.lifespan_context`, as the runner's `_add_lifespan_to_app` does). `fetch_player` tries the cable address, then the Wi-Fi one, 1.5 s to connect and 3 s in total, all satellites in parallel. `install.sh` runs `scripts/vault.py fetch satellite/sounds/anuncio_elevenlabs.wav` to `$DEST/announce_chime.wav`; a failure prints a warning and does not stop the install. Add `scripts/vault.py vault` to the `voice-gateway` paths in `ota/components.sh`, and `scripts/vault.py`, `vault/manifest.json` to it in `ota/release.json`.
- [ ] **Step 7:** Run the gateway suite in `friday:announce-test`, `bash ota/test_self_update.sh`, and `bash scripts/test.sh tests/agents/test_ota_server_install.py`. Expected: PASS.
- [ ] **Step 8: Commit** `feat(gateway): play house announcements as one stream`.

---

### Task 5: The satellite waits for the stream

**Files:**
- Create: `satellite/program/announce_player.py`
- Modify: `satellite/program/maestro.py` (`anuncio`), `satellite/program/friday_satelite.py` (`anuncio`, `_agir`, `_parar_tarefa_anuncio`, `encerrar`, `principal`), `satellite/program/porta_local.py`
- Test: `satellite/program/test_announce_player.py` (new), `test_maestro_anuncio.py`, `test_porta_local_anuncio.py`, `test_satelite_ligacao.py`

**Interfaces:**
- Consumes: header `X-Announcement-Sync` (Task 4); binary at `<program>/bin/friday-announce-player` (Task 6).
- Produces:

```python
class AnnouncePlayer:
    def __init__(self, source: str, folder: str, server: str, name: str, port: int = 8948,
                 output: str = "voice", log=print): ...
    async def start(self) -> None          # installs the binary, starts the child, keeps it running; no binary = stays off
    @property
    def running(self) -> bool
    async def token(self) -> str | None    # `pair-token` of the child; None when off
    def arm(self) -> None                  # forgets old start and end events
    async def wait_start(self, timeout: float) -> bool
    async def wait_end(self, timeout: float) -> bool
    def silence(self, hold_s: float) -> None   # SIGKILL now; the child comes back by itself after hold_s (a second call keeps the later instant)
    async def close(self) -> None

Maestro.anuncio(anuncio_id, agora, ocupado=False, idade_s=0, sync=False)
    # free and sync -> ("pronto", [("volume_alerta", True), ("luz", "falando"), ("anuncio_esperar", anuncio_id)])
GET /announce_player  -> {"token": "SP:..."} | 404 when the player is off | 401
criar_app(..., announce_token_fn=None)     # last parameter of criar_app and iniciar
```

- [ ] **Step 1: Write the failing tests of the player.** The "binary" is a small Python script made by the test: it writes its arguments to a file, runs the hook given in `--hook-start` or `--hook-stop` when it finds a trigger file, answers `pair-token`, and exits on demand.

```python
async def test_installs_the_binary_executable_and_replaces_a_changed_one(self): ...  # mode 0755 in folder
async def test_no_binary_stays_off_without_error(self): ...                          # running False, token None
async def test_arguments(self): ...   # -s server, --port 8948, -o voice, -n name, --state-dir, --control-socket, --fixed-volume, --buffer-ms 200, both hooks; --config is a file in folder; no --allow-unpaired
async def test_pair_token_uses_the_same_empty_config(self): ...
async def test_start_and_end_events(self): ...
async def test_wait_start_times_out(self): ...
async def test_arm_forgets_events_of_the_stream_before(self): ...
async def test_silence_kills_now_and_the_child_returns_after_the_hold(self): ...     # hold 0.5: dead within 0.2 s, not running at 0.4 s, running at 2 s
async def test_a_silenced_child_does_not_grow_the_restart_wait(self): ...
async def test_child_that_dies_is_restarted_with_a_growing_wait(self): ...           # 1, 2, 4 ... 60 s with a fake sleep; back to 1 after 60 s alive
async def test_close_leaves_no_process(self): ...
async def test_token_is_never_logged(self): ...
```

- [ ] **Step 2: Implement `announce_player.py`.** Start the child without a shell. `sendspin-cli` reads `/etc/sendspin-cli.conf` (the music player's file) unless `--config` names another file, and 1.0.1 refuses that file. So the child **and** `pair-token` get `--config` with an empty file in `folder`. The subcommand comes first: `<binary> pair-token --config <file> --control-socket <socket>`; the token is the `SP:...` word of its output. Events come from the documented hooks: each hook runs `echo start` or `echo end` into a FIFO in `folder` that the program holds open for reading and writing. The child's output goes to `folder/player.log`, emptied at each start. The program's own service stops the child if the program dies (same cgroup). Run the tests. Expected: PASS.
- [ ] **Step 3: Write the failing tests of the maestro and the port.**

```python
def test_sync_and_free_waits_for_the_stream(self): ...        # the "pronto" tuple above; estado == "anuncio"
def test_sync_and_busy_queues_and_later_plays_its_file(self): # "na_fila"; after the close the action is anuncio_tocar, not anuncio_esperar
def test_sync_in_dnd_is_silent(self): ...                     # ("calado", [])
def test_word_while_waiting_cuts_and_opens_the_conversation(self): ...   # same actions as for anuncio_tocar
def test_button_while_waiting_stops(self): ...
def test_without_sync_nothing_changes(self): ...
async def test_header_reaches_the_program(self): ...          # sync=True only for "1"
async def test_announce_player_route_token_404_401(self): ...
```

- [ ] **Step 4: Implement both.** `porta_local` calls `anuncio_fn(aid, idade_s=..., sync=...)`. The program passes `sync and player.running` to the maestro, so a satellite without a player answers `vou_tocar` as today. Run the tests. Expected: PASS.
- [ ] **Step 5: Write the failing wiring tests** in `test_satelite_ligacao.py` with a fake player:

```python
async def test_stream_plays_and_the_file_does_not(self): ...            # start, end -> anuncio_fim; no tocar_wav; log "stream"
async def test_no_start_in_4_s_silences_the_player_then_plays_the_file(self): ...  # order: silence(chime + speech + 5), tocar_wav; log "file"
async def test_stream_that_arrives_late_is_not_heard_twice(self): ...   # the hold covers the whole file
async def test_no_end_event_closes_at_chime_plus_speech_plus_5_s(self): ...
async def test_wake_word_silences_the_player_at_once(self): ...         # anuncio_parar -> silence(5.0), also before the stream starts
async def test_cut_of_a_file_does_not_touch_the_player(self): ...
async def test_music_goes_down_while_waiting_and_comes_back(self): ...  # should_duck True in "anuncio", False 1 s after the end
```

- [ ] **Step 6: Implement.** `anuncio_esperar` starts one task: `arm()` **before** the HTTP answer leaves, `wait_start(4.0)`, then `wait_end(duration + 5)`, then the event `anuncio_fim`. When the start does not come: `silence(duration + 5)`, then today's `_tocar_anuncio`. `anuncio_parar` calls `silence(5.0)` when the current announcement is waiting or streaming. The server address is the host of `endereco_friday`, port 8937; without that setting the player stays off. Folder: `/home/jose/announce-player`. Start the player in `principal` after the local port; close it in the clean exit.
- [ ] **Step 7:** Run the whole program suite. Expected: PASS and nothing left in `TMPDIR`.
- [ ] **Step 8: Commit** `feat(satellite): wait for the common announcement stream`.

---

### Task 6: The binary in the satellite package

**Files:**
- Modify: `vault/manifest.json`, `agents/server/friday_server_agent/provisioning.py`, `agents/server/friday_server_agent/ota/packages.py`, `satellite/image/verify_image.sh`
- Test: `tests/agents/test_ota_packages.py`, `tests/agents/test_server_provisioning.py`

**Interfaces:**
- Produces: `program/bin/friday-announce-player` in the package; `VAULT_OPTIONAL: frozenset[str]` in `provisioning.py`.

- [ ] **Step 1: Write the failing tests:** the package has the binary; a release whose manifest has no `satellite/announce-player/` is still packed, without it; a manifest without `satellite/sounds/` is still refused with `vault_error`.
- [ ] **Step 2: Implement.** `VAULT_FOR_BUNDLE["satellite/announce-player/"] = "program/bin/"` and `VAULT_OPTIONAL = frozenset({"satellite/announce-player/"})`. The refusal of a missing set skips the optional ones, in both files that check it. Run the tests. Expected: PASS.
- [ ] **Step 3: Put the binary in the vault** (on the VM). Download `sendspin-cli-1.0.1-linux-arm64.tar.gz` from the `v1.0.1` release of `Sendspin/sendspin-cpp-cli`; its sha256 is `5d3c84394dd2af0b40bfdcf6473b08209747485cec602d34eedd46421da4a4f6`. Store `usr/local/bin/sendspin-cli` from it as `satellite/announce-player/friday-announce-player` with `scripts/vault.py put`. `scripts/vault.py verify` ends with 0. Its licence is Apache 2.0: keep the source text in the manifest entry.
- [ ] **Step 4:** `verify_image.sh` checks that the file is in the release folder of a new image. If the System OTA inventory exists in `master` by now, declare the binary and `aiosendspin` there.
- [ ] **Step 5: Commit** `feat(ota): announcement player in the satellite package`.

---

### Task 7: Everything together, without sound

**Files:**
- Create: `tools/announcements/silent_check.sh`, `tools/announcements/README.md`

**Interfaces:**
- Consumes: Tasks 3 to 6.

- [ ] **Step 1:** Write the check. On the VM, in `friday:announce-test`, it starts the real `AnnounceStream` on a free port with a temporary state folder and a generated WAV. On both satellites it starts the real binary from a temporary folder, port 8949, output `null`, through the real `AnnouncePlayer`. It ends in less than 60 s, touches no production service, and removes everything it made.
- [ ] **Step 2:** It checks and prints one line each: both pair; both start (log times within 1 s); one is silenced in the middle and the other ends; the silenced one (hold 1 s) is connected again within 4 s and gets no audio; a second announcement has both; after a restart of the server both connect again without a new pairing.
- [ ] **Step 3:** Run it. Expected: six `ok` lines, exit 0. **Tell the owner before running it on the satellites; it makes no sound.**
- [ ] **Step 4: Commit** `test: silent end-to-end check of announcements`.

---

### Task 8: Documents, release and proof (PR 2)

**Files:**
- Create: `docs/how-it-works/announcements.md`
- Modify: `docs/how-it-works/README.md`, `docs/how-it-works/satellite-music.md` (a link)

- [ ] **Step 1:** Invoke the skill `writing-friday-how-it-works` and write the page: who speaks, stream or file, the table of §7.3 of the spec, trust, logs, known limits. `python3 -I scripts/check_how_it_works.py` ends with 0.
- [ ] **Step 2:** `FRIDAY_TEST_IMAGE=friday:announce-test bash scripts/test-all.sh`. Expected: `ALL GREEN`.
- [ ] **Step 3:** Whole-branch review, then the desk test of the house rules, then fix what they find.
- [ ] **Step 4:** PR description from the template, with the text for the next release notes. The promotion gate is §10 of the spec, items 1 to 6, each with `Pass:`, plus the two heavy release items. It needs both satellites on the alpha channel. `python3 scripts/pr_check.py --body FILE`, then open the PR as ready. Check every CI job.
- [ ] **Step 5: Stop.** Merge, tag, the change of channel and the test with sound need the owner's OK.
- [ ] **Step 6:** After the gate passes, remove the prototype (`poc.sh clean` in the house tools).

---

### Task 9: House script (outside the repo)

**Files:**
- Modify: `/config/scripts.yaml`, `/config/automations.yaml` (one call), house documents
- Spec: `/config/docs/superpowers/specs/2026-12-23-broadcast-script-design.md`

- [ ] **Step 1:** Only after both satellites run PR 2 and the gate passed. Back up both files as `<file>.bak.YYYYMMDD_synced_announcements`.
- [ ] **Step 2:** Invoke `designing-for-friday` and run `scripts/what_she_knows.sh` for the subject: the script is also a voice tool. Write its new description and fields.
- [ ] **Step 3:** Change the script: field `announce_on_alexa` (boolean, default `false`) around both `notify.alexa_media` steps, with today's quiet rules inside; field `device_id` passed to `friday.announce` only when given; field `undefined` renamed to `phone_device`; `mode: queued`, `max: 10`. `continue_on_error` on every speech step, so the push always goes out.
- [ ] **Step 4:** Add `announce_on_alexa: true` to the washing machine leak automation, and to no other.
- [ ] **Step 5:** Check the configuration, then reload scripts and automations. Read the script back from the API: the field names and the mode are the new ones.
- [ ] **Step 6: With the owner present:** one announcement for all, one with `device_id`, two in a row. Expected: in sync; one room; both heard in order. The other speakers stay silent in all three.
- [ ] **Step 7:** Update the house instructions, the announcements document and the memory. The way back is the backup plus a reload.
