# Community field reports: direction, beam lock and TV rejection on XVF3800 and sibling XMOS chips (as of 22 Dec 2026)

Labels: **[code]** read in source at the named commit; **[doc]** stated by a project's own docs or PR text; **[user]** reported in an issue or forum; **[sim]** simulation only; **[inference]** mine. Nothing was run on a device. This note extends, and does not repeat, `2026-11-17-xvf3800-beam-lock.md`.

Short names for sources:
- formatBCE = https://github.com/formatBCE/Respeaker-ESPHome-integration (commit 48cb3ae, 19 Dec)
- ava = https://github.com/knoop7/ava-mods, `sources/devices/respeaker-xvf3800-support` (commit 213ff3c, 3 Oct; Android/Shield + XVF3800 USB fw 2.1.0 48k2ch)
- xvf-lab = https://github.com/TONY0043/xvf3800-lab (commit d14cacd, 24 Nov; Linux USB fw 2.1.1)
- remcom = https://github.com/remcom/Satellite1-XMOS (169eb99, 22 Dec) and https://github.com/remcom/Satellite1-ESPHome (cde515c, 17 Dec); unofficial fork, XU316 4-mic
- dbirks = https://github.com/dbirks/robot (02b0912, 13 Oct; Reachy Mini Lite, linear XVF3800)
- Seeed repo = https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY

## 1. How do projects decide the direction of the wake word?

### Takeaway
Most take one sample of the auto-select beam at the trigger (formatBCE and forks, Reachy shell). The two more careful designs (ava; remcom on XU316) look **backwards** over a window and discount whatever was already sounding before the wake word, which is aimed squarely at a continuous TV.

### Cited Findings
- **[code]** formatBCE: one sample. `lock_beam()` uses the cached auto-select azimuth (`AEC_AZIMUTH_VALUES[3]`) if at most `AZIMUTH_MAX_AGE_MS` old, else one read; writes [θ, θ] then on. While locked, the LED reads index 0. — [respeaker_xvf3800.cpp](https://github.com/formatBCE/Respeaker-ESPHome-integration/blob/48cb3ae/esphome/components/respeaker_xvf3800/respeaker_xvf3800.cpp)
- **[doc]** Since 27 Nov the idle 10 Hz poll runs only with Beam lock on: each DSP read can make one LED show a wrong colour, and that poll was 10 of ~16 reads per second. — [PR #121](https://github.com/formatBCE/Respeaker-ESPHome-integration/pull/121)
- **[code]** ava: background poll every **150 ms**, ring of 48 readings, `AEC_AZIMUTH_VALUES` + `AEC_SPENERGY_VALUES`. At wake: "now" window = **1.5 s** before the event, baseline = the **4.5 s** before that; readings are binned in 24 sectors of 15°, energy-weighted; the winner is the sector with the largest **onset** (now minus baseline) above an energy threshold, outside interference zones. — [BeamTracker.java](https://github.com/knoop7/ava-mods/blob/213ff3c/sources/devices/respeaker-xvf3800-support/src/com/ava/mods/respeaker/BeamTracker.java)
- **[code]** ava uses **only beam indices 2 and 3** (free-running and auto-select) for estimation: "Index 0 and 1 report the set points of the fixed beams - even after release - and ... hear every voice almost fully. The lookback once locked twice onto the opposite beam (speaker + 180 degrees) of the previous lock that way." Same file.
- **[doc]** ava measured silence as exactly 0 speech energy and speech as 50,000 to >800,000 on `AEC_SPENERGY_VALUES` (setting description). — [manifest.json](https://github.com/knoop7/ava-mods/blob/213ff3c/sources/devices/respeaker-xvf3800-support/manifest.json)
- **[code]** ava tracks during the command every 120 ms (follow the fixed beam), and reuses the last direction for follow-ups within 20 s; pipeline watchdog 120 s. — BeamTracker.java (link above)
- **[code/doc]** dbirks: wake DOA → both fixed beams, elevation 0, gating off; released within ~1 s of the lease ending so wake-word spotting always hears the auto beam. "Not yet measured: actual off-axis attenuation in the room." — [xmos_tuning.py](https://github.com/dbirks/robot/blob/02b0912/shell/audio/xmos_tuning.py), [ADR 0005](https://github.com/dbirks/robot/blob/02b0912/docs/adr/0005-xvf3800-hardware.md)
- **[doc]** remcom (XU316, own DOA): uses DOA results of **~0.75–1 s** before the report, **skipping the last ~300 ms** (wake-engine latency), with a novelty penalty for directions heard while idle; DOA smoothing lowered to 0.7; ~50 results vote. The XMOS steers within one 15 ms frame. — [README](https://github.com/remcom/Satellite1-XMOS/blob/169eb99/README.md), [voice-simulation.md](https://github.com/remcom/Satellite1-XMOS/blob/169eb99/docs/voice-simulation.md), [XMOS.md](https://github.com/remcom/Satellite1-ESPHome/blob/cde515c/docs/XMOS.md)
- **[user]** After abandoning focused beams, a robot builder (I2S fw) uses the **free-running beam** azimuth, ignores readings within ±2.5° of the post-reboot "home" direction, requires many consistent readings, and polls at ~17 Hz: fixed sources at N/E/S/W held 95–100% of the time. — [Seeed #44](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/44)

### Inferences
- ava's onset-over-baseline and remcom's novelty penalty are two independent arrivals at the same idea: "loudest now" or "most frequent" picks the TV.
- A median of speech-flagged samples (our v0 recipe) does not by itself reject a TV that talks throughout the window; a baseline subtraction would.

### Gaps
- No project published an accuracy figure for wake-word direction with a TV on real XVF3800 hardware.
- No project compares window lengths or polling rates on hardware.

## 2. Two fixed beams at different angles, gating, PP_ATTNS_*, wake word on several beams

### Takeaway
One project (xvf-lab) points the two fixed beams at different directions and gets large, clean inter-beam level differences; the chip's own gating chops speech and is gain-sensitive. No project found that runs a wake word on more than one beam, and `PP_ATTNS_*` is set in one firmware with no measurement.

### Cited Findings
- **[user]** xvf-lab setup: beam 1 at the user (90°), beam 2 at the others (270°, ~2 m); `GATING=0`, `PP_AGCONOFF=0`, `OP_L=[6,0]`, `OP_R=[6,1]`; software compares 300–3400 Hz power per ≤1 s segment. User speaking: L−R median **+19.4 dB** (min +8.8); others speaking: **−13.5 dB** (max −6.0); at mic gain 10: +22.8 / −9.1 dB. Threshold +1.5 dB gave 100% kept / 0% leaked, **on the same recordings used to set it** (author says optimistic). Live mic mode unverified. People, not a TV. — [HANDOFF.md](https://github.com/TONY0043/xvf3800-lab/blob/d14cacd/HANDOFF.md) (Korean)
- **[user]** Same project with `AEC_FIXEDBEAMSGATING=1` (USB L = beam 1): at mic gain 10, 78% of own speech kept, 8 cuts in 12 s; at gain 90, 96% kept, 1–2 cuts; 0% leak both. Gating cuts hard (no fade), and after writing beam angle/mode again, even the same values, gating **did not open for ~45 s**. Conclusion: software comparison beat on-chip gating. — same file
- **[code/doc]** ava: command routing switches **both** USB channels to the ASR output of fixed beam 0 (`[7,0]`), back to `[8,0]`/`[7,3]` at release, and restores routing after a crash. Second fixed beam duplicates the speaker's angle unless gating + a manual interferer are set. Gating setting: "mute beams outside the active direction. **Measured without effect against a nearby source** - the open beam still carries the whole room." — BeamTracker.java, manifest.json (links above)
- **[doc]** ava offers a choice of idle wake-word routing (factory, both ASR, both conference); code comment: with a distant TV running, "the wake word barely got through in the factory routing". — BeamTracker.java
- **[code]** An ESP32/Pipecat firmware sets `PP_ATTNS_MODE=1, NOMINAL=1.0, SLOPE=1.0`, with `FIXEDBEAMSONOFF=0`; no measurement for ATTNS. — [media.cpp](https://github.com/Kyzcreig/pipecat-esp32-xvf3800/blob/8bcc38a/src/media.cpp)
- **[code]** Sebastian (XIAO firmware) uses a configured static fixed azimuth with verified writes and fails closed, for AEC convergence, not TV rejection: adaptive beam "never converges", fixed converges in ~1 s. — [xvf_aec.zig](https://github.com/Zetesis-Labs/Sebastian/blob/f4a3888/firmware/main/xvf_aec.zig)

### Inferences
- Two beams at different angles is mainly useful as a **measurement** (which side was louder), not as suppression.
- Since ava saw a nearby source pass through the "other" beam almost fully, the ±20–30 dB contrast in xvf-lab (opposite directions, user close) should not be assumed for a TV at distance or at a small angular separation.

### Gaps
- No wake-word-per-beam project found (GitHub code search and web search).
- No measured effect of `PP_ATTNS_*` found anywhere searched.

## 3. Wrong locks, stuck DoA, clicks, level steps, USB reads

### Takeaway
The most serious field problem is the chip itself: focused beams can latch a wrong azimuth for up to a minute, differently at each power-up, and only `REBOOT` is a confirmed reset. No report was found of clicks from switching output routing, nor of USB control reads disturbing audio on a Pi.

### Cited Findings
- **[user]** 4 units, I2S 16 kHz fw 1.0.4–1.0.9, static source: share of readings within 35° of truth swung from 12% to 99% between identical runs; beams 0/1 held one (sometimes wrong) azimuth for 60 s; a persistent stray at raw ~86–92° on all units; restart of the host does not reset beams (old direction stays 15–20 s). — [Seeed #44](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/44)
- **[user]** Same issue, fixed mode on with default azimuth 0: beams 0/1 report 0 and `DOA_VALUE` = [0,1] constantly; beams 2/3 keep giving directions; runs became repeatable (54/53/55%) but ~30% of readings at 255–256° in short bursts.
- **Vendor reply** (Seeed staff, 12–13 Nov): with `FIXEDBEAMSONOFF=1` "the LED mainly selects and holds one of the two fixed directions. It does not continuously track"; [0,1] is expected with fixed beams at 0°; **no documented command re-acquires the adaptive focused beams; `REBOOT` is the only confirmed reset** (~1.5 s, saved settings survive); toggling fixed mode not confirmed to reset them. Same issue.
- **[user]** DoA frozen when another LED effect is active (old firmware; fixed in I2S 1.0.8). — [Seeed #16](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/16), [#35](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/35)
- **[code]** USB `DOA_VALUE` above 255° was wrong in the Seeed sample code that read one byte; fixed 17 Nov. — [PR #45](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/pull/45)
- **[doc]** Measured on a linear reSpeaker Flex: DoA runs **pre-AEC**; quiet room ~87°, device playing through its own speaker pins ~353°. — [hermit xvf3800.md](https://github.com/heysudo/hermit/blob/97825b2/hermit/docs/xvf3800.md)
- **[user]** A home assistant developer (XVF3800 + Python) found the processed DoA (`SELECTED_AZIMUTHS[0]`) unstable with background audio (mode 165.91°, jumps to 332°, 282°, 267°) and judged the direction filter less reliable than hoped. — [kza session notes](https://github.com/mastar02/kza/blob/0fd3d16/docs/research/2026-05-31_SESION_CONSOLIDADA_wake_alucinaciones.md) (Spanish)
- **[user]** Clicks at 512-frame boundaries on 48k2ch USB capture were **not** the firmware: FFmpeg AVFoundation on macOS dropped buffers. — [Seeed #39](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/39)
- **[user]** I2C setups: LED colour glitches attributed by formatBCE to reads landing while XMOS drives the LEDs; a user still saw them with all polls off (contradiction); I2S firmware 1.1.0 fixed it for the reporter. — [formatBCE #115](https://github.com/formatBCE/Respeaker-ESPHome-integration/issues/115); see also open [Seeed #48](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/48) (I2C timeouts)
- **[user]** Reachy Mini Lite (USB, fw 2.1.4): intermittent digital-zero capture with control reads timing out, cleared by `REBOOT`; cause unknown, not tied to polling. — [reachy_mini #1628](https://github.com/pollen-robotics/reachy_mini/issues/1628)
- **[doc]** Sat1/XU316 (remcom): with the top cover on, reflections make the measured direction unreliable and the beam may point wrong; direction features require the cover off. — [v2.0.0 release](https://github.com/remcom/Satellite1-ESPHome/releases/tag/v2.0.0), XMOS.md

### Inferences
- Indices 0/1 must never feed the direction estimator: they are latched adaptive beams or our own old set points.
- Seeed's "selects and holds one of the two fixed directions" suggests that in fixed mode the reported selection does **not** wander to the free beam. It speaks of the LED/DOA, not of the audio on `7 3`, so the background note's open question is narrowed but not closed.

### Gaps
- No report of a lock that failed to release on hardware (formatBCE issues created since September, as listed, show none).
- No report on click or level step when `AUDIO_MGR_OP_*` is switched live; ava does it on every command and documents no artefact either way.
- Nothing found on USB control polling disturbing audio on Pi 3/4. Absence of reports is not evidence of safety.

## 4. Has anyone used direction to ignore a TV?

### Takeaway
Yes, in small projects and mostly unmeasured: learned or calibrated "TV sectors", onset-based lock, and wake-word-only steering. The honest hardware report (ava) says the lock made no measurable difference with the device's own playback, and could not help when the TV was louder than the talker.

### Cited Findings
- **[doc]** ava "what to expect": own playback (music, TTS, video) is removed by AEC, 5/5 wake words and 9/9 commands, **lock on or off made no measurable difference**; nearby external speakers: locks landed on the person but the external audio still reached the transcript (near-field directivity <2 dB); **TV at a distance, louder than the speaker: wake word barely got through and no direction could be measured**; useful mainly against a quieter source at a distance in another direction. Beam lock is off by default. — [README](https://github.com/knoop7/ava-mods/blob/213ff3c/sources/devices/respeaker-xvf3800-support/README.md), [PR #3](https://github.com/knoop7/ava-mods/pull/3)
- **[code/doc]** ava interference zones: a direction carrying speech steadily for about a minute is blocked; zones fade after ~10 min; a "speaker map" of past command directions (half-life 3 days) slows learning there; up to 3 manual zones. No measured result. — same README, BeamTracker.java
- **[code]** kza: utterance classified `tv` if speaker unknown, DoA stable and within ±0.35 rad of a calibrated `tv_azimuth`; the value was still null (uncalibrated) in their July plan. — [source_classifier.py](https://github.com/mastar02/kza/blob/0fd3d16/src/ambient/source_classifier.py)
- **[doc]** Sebastian field finding (13 Jul): with an open session the TV is treated as user turns and the adaptive beam aims at the TV; plan: session beam lock, then drop turns whose DoA disagrees with the wake DoA, then speaker verification as "the durable fix". No result of the beam-lock layer found. — [ROADMAP.md](https://github.com/Zetesis-Labs/Sebastian/blob/f4a3888/ROADMAP.md)
- **[doc]** hermit proposes (open, unimplemented) raising the wake threshold when DoA sits on the speaker during music and gating follow-ups on the wake direction. — [hermit #4](https://github.com/heysudo/hermit/issues/4)
- **[sim]** remcom, talker + TV (6×5 m room, RT60 0.39 s, TV 4 dB quieter than talker): with the naive DOA rule the beam went to the TV (**0/9** wake words within 45°); DOA pointed at the talker in only 43% and at the TV in 21% of frames where the talker was >3 dB louder than everything else. With noise-CSD subtraction, smoothing 0.7 and latency-skipping wake rule: **8/9** (mean error 24°). Channel-1 SNR with TV vs a plain mic pair: 3.3 → 4.2 dB at the wake word, 3.7 → 4.5 dB for commands, i.e. **under 1 dB**; with fan noise 6.5 → 12.0 dB. TV directly opposite the talker still failed in one scene. Wake detection, real VNR, housing and movement not simulated. — [voice-simulation.md](https://github.com/remcom/Satellite1-XMOS/blob/169eb99/docs/voice-simulation.md)
- **[doc]** remcom's default: "Wake word only" steering so a TV cannot pull the beam; the TV "stays in the blocking beam, where it gets cancelled" (design claim). — [XMOS.md](https://github.com/remcom/Satellite1-ESPHome/blob/cde515c/docs/XMOS.md)
- **[doc]** dbirks: on the linear array a TV straight in front or behind the user's axis cannot be helped; its ADR says DOA alone cannot veto a TV behind the robot. — [ADR 0003](https://github.com/dbirks/robot/blob/02b0912/docs/adr/0003-dual-mode-attention.md), xmos_tuning.py

### Inferences
- Direction helps follow-up/turn gating more plausibly than it helps suppression: rejecting audio by angle needs only a good estimate, while attenuating it needs directivity that this small array largely lacks.

### Gaps
- No project reports TV false-accept counts before and after any direction feature.

## 5. 6-channel firmware (raw mics, per-beam output) for software beam selection

### Takeaway
Per-beam selection does not require 6-channel firmware: two processed beams can be routed to the two USB channels of the 2-channel firmware (xvf-lab). 6-channel users want raw mics for their own DoA; no software beam selector built on it was found.

### Cited Findings
- **[doc]** `v2.1.0_16k6ch` channel map (Seeed): CH0 = user-chosen output (8,0), CH1 = ASR (7,3), CH2–CH5 = raw mics 1–4. — [Seeed #38](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/38)
- **[user]** A beta 48 kHz 6-channel USB firmware was offered for custom DoA; raw level ~25–30 dB below the XVF3000 and "some popping sounds" (unexplained). — [Seeed #40](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/40)
- **[user]** v2.0.8 6-channel firmware had silent raw channels 2–5 (title). — [Seeed #22](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/22); xvf-lab notes an `amixer -c <card> cset numid=8 on,...` step when channels 3–6 are silent ([README](https://github.com/TONY0043/xvf3800-lab/blob/d14cacd/README.md))
- **[code]** xvf-lab: 2-channel fw 2.1.1, `OP_L=[6,0]`, `OP_R=[6,1]` (category 6 = processed beams). — HANDOFF.md
- **[doc]** Chorus (XU316, design only): XU316 AEC is compiled for at most 2 mics, so 8-mic direction finding was moved to the host on raw channels. — [Chorus PR #70](https://github.com/Teagan42/Chorus/pull/70)

### Gaps
- No result for host-side beam selection on XVF3800 raw channels. Raw channels are before AEC, so a host solution would need its own echo handling (**[inference]**).

## 6. Measured numbers, lock on vs off

### Takeaway
No WER, wake-miss-rate or dB measurement of lock on versus off on real XVF3800 hardware with a TV was found. The only on/off comparison is ava's "no measurable difference" against the device's own playback.

### Cited Findings
- **[doc]** ava: 5/5 wake words, 9/9 commands, no difference on/off (own playback + robot vacuum). — ava README
- **[user]** xvf-lab: inter-beam contrast figures in section 2 (two-beam discrimination, not lock on/off).
- **[sim]** remcom: <1 dB SNR gain against a TV, ~5 dB against fan noise (section 4); different chip and pipeline.
- **[user]** formatBCE maintainer: works "better" since beam locking, no numbers. — [HA community, post 126](https://community.home-assistant.io/t/respeaker-xmos-xvf3800-esphome-integration/927241/126)

### Other sibling chips
- ReSpeaker Lite (XU316, 2 mics): a page showing DoA over I2C describes it as its **simulator extension**; "the shipping firmware exposes VNR and mute only". — [velxio](https://velxio.dev/examples/xiao-c6-respeaker-doa/)
- Satellite1: direction, beam steering and wake steering exist only in the remcom fork (not official FutureProofHomes); its direction was tuned mostly in simulation and LED position was not calibrated. — [XMOS.md](https://github.com/remcom/Satellite1-ESPHome/blob/cde515c/docs/XMOS.md)

### Gaps
- Home Assistant Voice PE: no direction or beam feature surfaced in issue searches; its XMOS source was not read.
- XVF3510/XVF3610: no field reports on direction or TV rejection found.
- Reddit and xcore.com: searches returned no relevant threads (the engine may not index them). The HA community thread's recent posts were only seen as truncated previews.
- FutureProofHomes official firmware, OpenVoiceOS and Wyoming satellites: no XVF3800 beam-lock implementation found; an OVOS skill only tracks `DOA_VALUE` for LEDs ([PR/issue #10](https://github.com/Collins1738/ovos-openclaw-skill/issues/10)). Search was not exhaustive.
