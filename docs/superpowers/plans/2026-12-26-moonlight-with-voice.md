# Moonlight and Voice on the Same Pi 3 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.
> Steps use checkbox (`- [ ]`) syntax for tracking. Do not start Task 1 before Gate 0 has a result.

**Goal:** A person plays a PC game on the TV through the MK2 (living room, Pi 3 B, XVF3800), and "Friday" still works.

**Architecture:** The satellite finds the game by itself: a process named `moonlight` runs. While it runs, the program
stops the second wake word process (the listening beam), and the agent does not reboot or update the Pi. A systemd unit
starts the game with fixed, measured options. There is no new setting in Home Assistant.

**Tech Stack:** Python 3.13, `unittest` (program), `pytest` (agent), systemd, moonlight-embedded 2.7.1 (MMAL).

Status: plan, 26/12/2026. Nothing is implemented. Nothing in production was changed to write it.

## 1. What was found (26/12/2026, read only)

The owner already plays on the MK2. `moonlight-embedded` 2.7.1 was installed on 22/11. There are measurements of 25/11 in
`~/diag/rodadas/*.csv` on the MK2. `rate` is `captura_taxa`: 1.00 is real time.

| Round of 25/11 | HDMI | Stream | Rate |
|---|---|---|---|
| `base_idle` | 1080p | none | 0.95 to 1.02 |
| `ml720_semvoz`, `ml720_jogando` | 1080p | 720p60 | 0.82 to 0.93 (one window of 1.02) |
| `bis_audio_null` | 1080p | game without sound output | 0.85 to 0.96 |
| `bis_fake` | 1080p | video received, probably not decoded | 0.86 to 1.04, mostly 1.00 |
| `ml1080p30_hdmi720` | **720p** | 1080p30 | 0.89 to 0.98 |
| `ml720_hdmi720` | **720p** | **720p60** | **0.99 to 1.01, no overrun in 4 minutes** |

The options of the two `bis_` rounds are not in the files; their names and outputs suggest them.

The CPU was about 50% idle in all rounds. The network was the same in the good and the bad ones. The picture size made the
difference. So the probable limit is the memory bandwidth that the GPU and the CPU share, not the CPU time. This is an
inference: nobody measured the bandwidth.

Two things changed since these rounds, so they do not prove the state of today:

- The capture had its own defect in November: it lost audio in bursts of 20 to 35 minutes, also without a game. PR #73
  corrected it. Some of the bad rounds can contain such a burst.
- The voice had one wake word process. Today it has two, because of the listening beam.

Gate 0 measures the state of today.

## 2. Critical points

| # | Point | Evidence | Answer |
|---|---|---|---|
| C1 | **Our own watchdog reboots the Pi during a game.** `usb_watch.py` reboots after 3 windows (30 s) with a rate below 0.9. | PR #60 counts 14 reboots on 25/11. It is a draft since then, so v0.5.1 still does it. | Task 1 |
| C2 | **The picture size slows the voice.** | Table above. | 720p60 and HDMI 720p, Task 4 |
| C3 | **The voice costs two times what it cost in November.** Main process about 70% of a core, listening beam 70% to 87%, `arecord` 10%. | `top` and `listen_hour`, 26/12 | Task 3 |
| C4 | **Our own OTA can install during a game.** `ota.py` `_safe` looks at conversation, timers, alarm and music, not at a game. System OTA already looks. | `ota.py:481`, `system_ota.py:529` | Task 2 |
| C5 | **The RAM is short.** `gpu_mem=256` leaves 730 MB for Linux. About 300 MB are in zram; the MK1 has 5 MB there. | `free`, 26/12 | Gate 0, round D |
| C6 | **The power supply is at its limit.** A dip can cut the clock to 600 MHz. 61 dips between 12:00 and 13:00 on 20/12, with music at volume 100% on the XVF3800 speaker. 16 dips between 19:00 and 20:00 on 25/11, with games and reboots. None from 20:00 to 22:00 on 18/12, with the voice stopped for a game. | kernel log | Task 5 |
| C7 | **The game starts by hand, and the voice was stopped by hand.** On 18/12 the voice was off from 20:11 to 22:01, until a reboot: no wake word, timers or reminders in the living room. | journal | Task 4 |
| C8 | **The gamepad changes its name** (`2563:0973`, then `045e:028e`), so a fixed `-input` path fails. | kernel log, shell history | Task 4 |
| C9 | **The boot configuration is only on the card:** `gpu_mem`, `vc4-fkms-v3d`, `hdmi_mode=4`, `video=HDMI-A-1:1280x720@60`. A new image loses it. | `config.txt`; not in the repo | Task 4 |
| C10 | **Moonlight needs old parts:** the MMAL decoder and probably the `fkms` display. A new kernel can remove them. Its own package source also updates through System OTA. | `libmoonlight-mmal.so` | Task 6 |
| C11 | **Memory limits of systemd do nothing here:** the kernel starts with `cgroup_disable=memory`. CPU weights work. | kernel command line | Do not use `MemoryMax` |

The MK1 (Jabra, office) has no TV and is out of scope.

## 3. Decisions of the owner

The plan uses the recommended answer until the owner says something else.

| # | Question | Recommended | Why |
|---|---|---|---|
| D1 | What does the voice lose during a game? | Only the listening beam. The automatic beam still hears both words. Conversation, timers and reminders stay. | It is the state that gave 0.99 to 1.01. The cost: with loud game sound she can miss more calls. |
| D2 | Which picture? | 720p60 | The only one measured at real time. 1080p60 is what the old commands ask for. |
| D3 | How does a game start? | First a command on the Pi (Task 4). Voice or a button in Home Assistant comes later, in its own design. | It needs the PC on and the TV on the right input. That is a separate behaviour. |

## 4. Global constraints

- Branch from `origin/master`, in a worktree. No deploy, merge or tag without the OK of the owner.
- No load test on the MK2 without the OK of the owner. He must be at home, because he plays.
- One heavy process at a time on a Pi 3. The game counts as one.
- No new entity, switch or setting in Home Assistant. No shadow mode.
- The voice must come back alone when the game ends, also after a crash of the game.
- A stopped capture and a new `error -71` must still reboot the Pi during a game: those are real USB failures.
- Code, names and commits in English. If the code differs from this plan, stop and report.
- Each PR adds its text to `docs/release-notes/next.md` and updates its page in `docs/how-it-works/`.

## 5. Gate 0: does it work today, without new code?

About 20 minutes with the owner. It decides if Tasks 1 to 6 are worth it. `listen_beam` changes with no restart, so no
deploy is necessary. The PC runs Sunshine. Each round is 3 minutes of real play, and the owner says "Friday" 10 times from
the sofa in rounds B and C.

| Round | Game | `listen_beam` | `gpu_mem` |
|---|---|---|---|
| A | no | on | 256 |
| B | 720p60 | on | 256 |
| C | 720p60 | **off** | 256 |
| D | 720p60 | off | **128** (needs one reboot) |

- [ ] Get the OK of the owner. Write down the present `listen_beam`, `config.txt` and room volume.
- [ ] Every 10 s record: `captura_taxa`, `descartes_captura`, new `overrun!!!` lines, new `Undervoltage detected` lines,
      temperature, clock, `pswpin`, `MemAvailable`. Use `/status` of the local port and the kernel log.
- [ ] Record the dropped frames that Moonlight prints, and what the owner says about picture and delay.
- [ ] Stop round B after 2 windows in a row below 0.9. At the third one the watchdog reboots the Pi (C1).
- [ ] Put back `listen_beam` and `config.txt`. Confirm with `/status` and one "Friday".

**Pass, for a round:** at least 95% of the windows at 0.98 or more, no window below 0.95, no discarded audio, no new
undervoltage, at least 9 of 10 calls answered, and the owner accepts the picture.

| Result | Next |
|---|---|
| B passes | The listening beam can stay on. Skip Task 3. |
| C passes, B fails | The expected case. Do all tasks. |
| D passes | Task 4 uses `gpu_mem=128`. The Moonlight documentation names this value for the H.264 decoder. |
| C and D fail | Stop. Go to section 7. |

## 6. Tasks

### Task 1: the watchdog does not reboot for a slow capture during a game

**Files:** `agents/satellite/friday_satellite_agent/usb_watch.py`, `agents/satellite/friday_satellite_agent/__main__.py`,
`tests/agents/test_usb_watch.py`.

PR #60 has the logic, but its base is old: `run()` now has `installing`. Port it and close #60 with a link.

- [ ] Port the tests of PR #60. Run `pytest -q tests/agents/test_usb_watch.py`: the new ones fail.
- [ ] Add `busy: bool = False` to `UsbWatch.observe`. After the `capture_stopped` branch add `elif busy: self._slow = 0`.
- [ ] Add `busy=lambda: False` to `run()`, and pass `busy=system_ota.moonlight_running` in `__main__.py`. Do not copy the
      process scan of PR #60: `system_ota.moonlight_running` exists.
- [ ] Tests: 10 slow windows with `busy` give None; 3 slow windows after the game reboot; `error -71` and a stopped
      capture reboot with `busy`.

### Task 2: our own OTA waits for the end of the game

**Files:** `agents/satellite/friday_satellite_agent/ota.py`, `agents/satellite/friday_satellite_agent/__main__.py`,
`tests/agents/test_satellite_ota.py`.

- [ ] Failing test: with a game, `_safe(st, False)` is False and `_heavy_ready` starts its idle time again.
- [ ] Give the updater the same injected `streaming` function as `SystemOtaClient`. Use it in `_safe` only when `manual`
      is False: the install button still works.
- [ ] `system_ota.py:529` then has the check two times. Remove the second one only if all its tests stay green.

### Task 3: the program stops the listening beam during a game

**Before this task:** if Task 1 of `2026-12-26-pi3-hardware-use.md` (LiteRT) is installed, do round B of Gate 0 again. It
is step 4 of Task 6 there. If B passes, skip this task: the listening beam stays on during a game.

**Files:** Create `satellite/program/game_stream.py` and `test_game_stream.py`. Modify `feixe_escuta.py`,
`friday_satelite.py` (`_escuta_tique`), `test_feixe_escuta.py`, `test_satelite_feixe_escuta.py`.

**Interfaces:** `game_stream.running(proc="/proc") -> bool`. `FeixeEscuta.game(active: bool) -> None`.

- [ ] `game_stream.running`: True when a `/proc/<pid>/comm` starts with `moonlight`. An error gives False. The agent and
      the program are separate packages, so the program has its own small copy.
- [ ] Read it every 5 s in its own thread, never in the capture or event loop threads.
- [ ] `FeixeEscuta.game(True)`: `quer_ligado` returns False with the reason `game`. The order becomes `config_off`,
      `game`, `conversation`, no direction, guard. `game(True)` calls `_restart_counts()`: a game is not an overload.
- [ ] In `_escuta_tique`, a game calls `_escuta_desligar()`. This ends the process: a pause alone keeps its memory.
- [ ] At the end of the game the normal path of `_escuta_avaliar` starts it again.
- [ ] No notice to the owner. One journal line at each change: `{"game_stream": true}` or `{"game_stream": false}`.
- [ ] Tests: start and stop of a game; a game that starts in a conversation; `listen_beam` off before the game stays off
      after it; a satellite without the XVF3800 does nothing.
- [ ] Run `cd satellite/program && python3 -m unittest -q`.

### Task 4: one command starts the game with the measured options

**Files:** Create `satellite/game/friday-game`, `satellite/game/friday-game.service`, `satellite/game/README.md` and a
test with a fake `moonlight`. The install is optional: only on a satellite that has `/usr/bin/moonlight`.

- [ ] `friday-game` reads the PC address from `/etc/friday-satelite/game.json` on the card. No address goes in the repo.
- [ ] Options: `-720 -fps 60 -codec h264 -bitrate 8000 -audio plughw:CARD=b1,DEV=0`. The sound goes to the TV by card name.
      The default ALSA output is the XVF3800, and the game must not use it.
- [ ] Gamepad: use the first `/dev/input/by-id/*-event-joystick`. If there is none, say so and do not start.
- [ ] The unit runs as `jose` with `CPUWeight=50`; the default is 100, so the voice wins. No `MemoryMax` (C11), no
      real-time priority, no `Restart=`. It does not stop with the SSH session, and it never stops the voice.
- [ ] Before the start: refuse if the HDMI mode is not 1280x720, with a message that names the README.
- [ ] The README has the boot lines of C9, the value of `gpu_mem` from Gate 0, the pairing, and the way back.
- [ ] `config.txt` stays a manual step: System OTA stage 3 decided that it is never rewritten.

### Task 5: power

- [ ] With the owner: 2 minutes of music at 100%, then 2 minutes at 60%. Count the new `Undervoltage detected` lines.
      This tests the cause that 20/12 suggests.
- [ ] Repeat with the gamepad on a powered USB hub. It declares 500 mA, and the XVF3800 declares 400 mA.
- [ ] If the dips continue, change the supply and the cable first. Compare with the supply approved on 17/11.
- [ ] **Pass:** no new dip in 30 minutes of game with voice. Do not hide the dips with a lower clock.

### Task 6: updates do not break the game

- [ ] Tell the System OTA work (stage 3) about C10. On a satellite with Moonlight, a new kernel folder must have
      `overlays/vc4-fkms-v3d.dtbo`.
- [ ] Check if stage 1 updates `moonlight-embedded` from its own source. If it does, test one start of the game after it.

### Task 7: proof and documents

- [ ] Call the agent `executor-teste-de-mesa` (Sonnet) with the diff and this plan, before the final review.
- [ ] Run `bash scripts/test-all.sh`. Update `docs/how-it-works/direction-of-arrival.md` and `system-ota.md`.
- [ ] Promotion gate, on the alpha satellite: 30 minutes of a real game. **Pass:** the limits of Gate 0, no reboot, one
      reminder that rings in the game, and `listen.on` true again within 1 minute after the game.

**Order:** Gate 0, then 1 and 2 (they also fix today's problem), then 3 and 4. Task 5 does not depend on the others.

## 7. If the Pi cannot do it

1. **Less work per wake word.** The plan `2026-12-26-pi3-hardware-use.md` (branch `docs/pi3-hardware-plan`) moves the
   feature extractor to LiteRT (its Task 1). The scores did not change on real clips, 11 of them real activations. Its
   Task 3 also frees about 90 MB in each process, which helps C5. That session measured 43.0 to 25.7 ms for each frame on the MK1 (40% less). It estimates
   143% to about 95% of a core on the MK2, for the two processes. It did not measure the memory bandwidth or a game.
2. **Moonlight in the TV itself.** A Tizen port exists ([moonlight-chrome-tizen](https://github.com/OneLiberty/moonlight-chrome-tizen)),
   and the TV is a 2021 model. The Pi then has no game load at all. It needs the developer mode of the TV, and nobody
   tested our model, its delay or this gamepad. Do not update the TV firmware for it.
3. **Wake word on the VM during a game.** The Pi sends the microphone audio to the VM, which scores the words. It frees
   the most CPU, but "Friday" then depends on the network. It needs its own design.
4. **Another board for the game.** A Pi 4 or 5, or a small PC, leaves the MK2 as a satellite only.
