# XVF3800 beamforming, DoA and beam selection: official docs and user reports (as of 22 Dec 2026)

Labels: **[DOC]** = XMOS or Seeed documentation/code; **[USER]** = third-party report, not confirmed by the vendor unless stated; inferences and gaps have their own headings. This note adds to the repo note `2026-11-17-xvf3800-beam-lock.md`; it does not repeat it.

Source keys used below:
- UG = XVF3800 User Guide v3.2.1 (2024/10/29), https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_user_guide_v3.2.1.pdf
- PG = Programming Guide v3.2.1, https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_programming_guide_v3.2.1.pdf
- DS = https://www.xmos.com/documentation/XM-014888-PC/html/modules/fwk_xvf/doc/datasheet/03_audio_pipeline.html

Corrections to earlier notes:
- The "tuning the application" chapter is readable. The PDF UG holds the whole guide (extracted with pdftotext). Its chapter 4 adds nothing on fixed beams or DoA; the beam material is in UG §3.5 and Appendix table 10.1. What chapter 4 adds for us is ATTNS (§4.2.13) and AGC (§4.2.6).
- v3.2.1 (Oct 2024) is still the latest XMOS release. ([XMOS product page](https://www.xmos.com/develop/xvf3800))

## Q1. With AEC_FIXEDBEAMSONOFF = 1, can auto-select (category 6/7 source 3) still choose the free-running beam?

### Takeaway
XMOS never says so explicitly. The documentation implies the free-running beam keeps running in fixed mode and remains one of the three auto-select candidates; I found no statement that fixed mode excludes it.

### Cited Findings
- [DOC] "3: The "auto-select" beam; chooses the best of the previous three beams as an output" (0,1 = slow/focused, 2 = fast/free-running). No exception for fixed mode. — [UG table 3.2](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_user_guide_v3.2.1.pdf)
- [DOC] "The final stage of the pipeline automatically selects which beam to use as the output from the device." — [DS](https://www.xmos.com/documentation/XM-014888-PC/html/modules/fwk_xvf/doc/datasheet/03_audio_pipeline.html)
- [DOC] Fixed mode replaces only the focused beams: "the focused beams, numbered 0 and 1, can also be fixed in a specific direction"; "When using fixed mode, both focused beams must be fixed." — [UG §3.5.1](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_user_guide_v3.2.1.pdf)
- [DOC] The free-running beam is still active in fixed mode, since the noise canceller is driven by it: "A higher value indicates that the noise canceller may update when the free running beam is close to the fixed beam." — [UG §3.5.1, AEC_FIXEDBEAMNOISETHR](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_user_guide_v3.2.1.pdf)
- [USER] I2S firmware 1.0.8/1.0.9, fixed mode left at the default azimuth 0: "beams 0 and 1 report azimuth 0 and `DOA_VALUE` returns [0, 1] all the time; beams 2 and 3 still give a direction", with readings mostly near the real source (about 54%) and about 30% at 255-256 deg. So the reported auto-select azimuth (index 3) was not pinned to the fixed azimuth. — [issue #44](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/44)
- [DOC, Seeed staff reply on #44] "`AEC_FIXEDBEAMSONOFF=1`: The LED mainly selects and holds one of the two fixed directions. It does not continuously track a moving sound source." This is about the LED/DOA_VALUE, not about which audio auto-select outputs. — [issue #44](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/44)

### Inferences
- Category 7 source 3 (ASR output of the auto-select beam) should be assumed able to follow the free-running beam while locked. Routing to 7,0 (a specific focused/fixed beam) is the only documented way to guarantee the output comes from the fixed direction.
- The #44 observation and the Seeed reply conflict mildly (index 3 keeps moving vs. LED holds a fixed direction). They concern different outputs (AEC_AZIMUTH_VALUES vs DOA_VALUE) on different firmware (I2S 1.0.x, not USB 2.1.1).

### Gaps
- No vendor sentence on auto-select behaviour in fixed mode. No user measurement of the auto-select *audio* in fixed mode was found (web search and GitHub issue search).
- The repo already planned the metric to settle it from the satellite's own logs (fraction of fixed-mode records where az[3] is within 5° of az[2], plan `2026-11-26-two-beam-listening.md`); I found no recorded result in the files I searched.

## Q2. Update rate and smoothing of AEC_AZIMUTH_VALUES / AEC_SPENERGY_VALUES; meaning of speech energy; polling at 20-50 Hz

### Takeaway
The only documented timing is a 16 ms beamformer update. Speech energy is an undimensioned float, >0 meaning probable speech; its scale and smoothing are undocumented, and no safe polling rate is published.

### Cited Findings
- [DOC] "Beamformer update time | 16 ms". — [DS](https://www.xmos.com/documentation/XM-014888-PC/html/modules/fwk_xvf/doc/datasheet/03_audio_pipeline.html)
- [DOC] "Speech energy level values for each beam. Any value above 0 indicates speech. Higher values indicates louder or closer speech, however noise, echo and reverb can cause the energy level to decrease." Order: beam 1, beam 2, free-running, auto-select. — [UG table 10.1](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_user_guide_v3.2.1.pdf)
- [DOC] "During post-processing the speech energy (spenergy) is also calculated for each of the 4 beams. This value indicates whether speech is present in the beam as well as the amplitude. Non-zero spenergy means that the beam probably contains speech." — [UG §3.5.1](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_user_guide_v3.2.1.pdf)
- [DOC, Seeed staff] All-zero energy "is normal when no valid speech energy is detected... There is no separate register that reports the reason." — [issue #44](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/44)
- [DOC, Seeed staff] DOA_VALUE "includes smoothing and a short hold time" (no figures). Raw AEC_AZIMUTH_VALUES are not said to be smoothed. — [issue #44](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/44)
- [DOC] Control plane: the device "ensures processing of a single control command at a time"; a read may return a status telling the host "that it should poll the device for the completion of that read operation". — [PG §2.6](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_programming_guide_v3.2.1.pdf)
- [DOC] Seeed's host script retries a read up to 100 times, sleeping 10 ms, while status = 64 (SERVICER_COMMAND_RETRY). — [xvf_host.py](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/blob/master/python_control/xvf_host.py)
- [USER] Polling DOA_VALUE, AEC_AZIMUTH_VALUES, SPENERGY and SELECTED_AZIMUTHS at about 17 Hz over I2C was used for 60 s runs; the reporter saw unexplained all-zero energy stretches of 12-28 s in two full-loop runs (not seen in register-only runs; with drum-like, non-speech sounds, which Seeed says explains zeros). — [issue #44](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/44)
- [USER] Intermittent I2C timeouts with an ESP32-S3 host on I2S firmware 1.0.9 when writing LEDs or reading azimuths (open, 13 Dec 2026). This is I2C, not USB. — [issue #48](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/48)
- [USER] Vendor example rates: Seeed's XIAO DoA sketch polls every 250 ms. — [Seeed wiki](https://wiki.seeedstudio.com/respeaker_44mm_xiao_doa_vad/)
- [DOC] Bug fixed 17-18 Nov 2026 in Seeed's example `respeaker_get_doa.py`: it read one byte of DOA_VALUE, giving wrong angles above 255°; correct parsing is two little-endian uint16. — [PR #45](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/pull/45)

### Inferences
- Polling faster than about 60 Hz cannot give new beamformer information (16 ms). 20-50 Hz is below that bound, but each poll is one or more control transfers serialized with every other command (LEDs included).
- Control runs as separate firmware tasks from audio DSP, so moderate polling should not disturb audio; no document promises it.

### Gaps
- Units, range, frame averaging and hold/decay of SPENERGY; smoothing of AEC_AZIMUTH_VALUES; any supported maximum polling rate; any report (positive or negative) of USB polling degrading USB audio.

## Q3. Adaptation speed of focused vs free-running beams; onset-to-azimuth delay

### Takeaway
Only qualitative statements exist: focused beams are "relatively slow", the free-running beam is "rapid". No time constant or onset latency is published.

### Cited Findings
- [DOC] "The auto selection algorithm will switch between beams rapidly in some circumstances. The two focused beams update relatively slowly, but the free running beam is designed to be sensitive so that it can rapidly pick up the speech signal for a new talker entering the soundscape. As a result it can also pick up any noise signals present." — [UG §3.5.2](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_user_guide_v3.2.1.pdf)
- [DOC] "The XVF3800 uses a free running beam that scans the environment, identifies likely speakers and switches one of the two focused beams to that direction." — [UG §3.5.1](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_user_guide_v3.2.1.pdf)
- [USER] Focused beams can stay latched on one (sometimes wrong) azimuth for a whole 60 s run with a static non-speech source; after a source change "the old direction stays for 15-20 s"; after REBOOT all beams read raw ~90° and re-latch at the next loud transient within ~10 s. — [issue #44](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/44)
- [DOC, Seeed staff] "there is no documented command in the public control interface that forces the adaptive focused beams to re-acquire without rebooting. We also cannot confirm that toggling `AEC_FIXEDBEAMSONOFF` resets the adaptive beam state." — [issue #44](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/44)
- [USER] The same reporter's fix was to use the free-running beam azimuth as the source and require many agreeing readings (95-100% hold on fixed sources). — [issue #44](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/44)

### Inferences
- The #44 findings (percussive sources, I2S firmware) support the repo's 01-04/12 switch from SELECTED_AZIMUTHS[0] (derived from the focused beams) to the free-running beam.

### Gaps
- No measured or documented delay from sound onset to azimuth change.

## Q4. Semantics of the fixed-beam, ATTNS and ASR-output parameters

### Takeaway
Gating keeps at most one fixed beam audible (the higher-energy one); ATTNS is an AGC-gain reduction in non-speech that also biases auto-select away from noisy beams; ASRONOFF switches category 7 from mic residuals to per-beam ASR audio with a fixed linear gain.

### Cited Findings
All from [UG](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_user_guide_v3.2.1.pdf) unless noted [DOC].
- AEC_FIXEDBEAMSGATING: "With gating, fixed beams with a low speech energy will be muted. In addition, only one fixed beam will be active at a time; if both report a high enough speech energy, the one with the lower energy will be muted." uint8, default 0. (§3.5.1; table 10.1: "inactive beams are silenced")
- With fixed mode on, "the first two values [of AEC_SPENERGY_VALUES] are the speech energies of the fixed beams."
- AEC_FIXEDBEAMNOISETHR: "A lower value indicates that the noise canceller may update when the free running beam is further away from the focused beam." Two floats, valid range [0.0 .. 1.0].
- AEC_FIXEDBEAMSELEVATION_VALUES: "Elevation angles in radians for the beams in fixed mode. 0 - fixed beam 1, 1 - fixed beam 2. Default value(s): (0,0)".
- "Note: Since the azimuth angle provided by the DoA function is dependent on the measurements of the acoustic path, the values reported by AEC_AZIMUTH_VALUES might not precisely match the fixed beam azimuth value."
- AUDIO_MGR_SELECTED_AZIMUTHS: "The processed DoA uses speech energy to select from the DoA on each fixed beam to provide the direction of a speaker. NAN will be returned if neither of the fixed beams contain speech." ("fixed beam" here reads as beams 0/1; §3.5.2 says it "will be NAN if there is no speech".)
- ATTNS: the parameters "control an additional reduction in AGC gain during non-speech periods". PP_ATTNS_MODE "both functions as a specifier of whether the ATTNS is in use and whether bias is applied against selecting beams with high noise as the autoselected beam." "0 - The ATTNS is off; 1,2 - The ATTNS is on" and "Setting ATTNS mode to 1 and 2 has the same effect." Default 0. (§4.2.13)
- "this module has no effect when PP_AGCONOFF is set to 0."
- PP_ATTNS_NOMINAL: "Setting ATTNS_NOMINAL > 1 should provide more noise suppression during silence" (§4.2.13.1). **Conflict:** table 10.1 and xvf_host.py give valid range [0.0 .. 1.0], default 1.0.
- PP_ATTNS_SLOPE: extra attenuation "(agcgain_nominal/agcgain_current)^attns_slope. With a value of 1.0 the amount of noise in the output remains approximately the same, independent of the agc gain." Range [0.0 .. 5.0].
- AEC_ASROUTONOFF: "if set to 0, the AEC residuals are output, one channel per microphone, if set to 1, the ASR processed output is used, where each channel is associated with a beam from the beamformer." XMOS default 0.
- AEC_ASROUTGAIN: "Fixed gain applied to qsr output, i.e., only applied if ASROUTONOFF==1.. Valid range: [0.0 .. 1000.0] (linear gain factor). Default value(s): 1.0".
- ASR output: "The ASR audio is extracted after the beamformer, and it is not fed into the post processor. This means it has no noise suppression". "One recommendation is an output level of -52 dBov for a 61 dBSPL level at the device." (ch. 8)
- AGC "is applied equally to all four processed outputs", and it measures "the signal power of the free-running beam" against PP_AGCDESIREDLEVEL (§4.2.6).

### Inferences
- ATTNS acts on AGC gain in the post-processor, and the ASR output bypasses the post-processor, so attenuation should not reach channel 7,3. Its selection bias acts on auto-select and therefore could change which beam feeds 7,3. Neither point is stated.
- Because the AGC follows the free-running beam, a TV captured by that beam influences the gain of the processed (category 6/8) channel.

### Gaps
- Threshold that gating means by "high enough speech energy"; elevation zero reference and sign; NOISETHR's metric.

## Q5. Placement, geometry, front/back, accuracy, range

### Takeaway
XMOS publishes range (0.3-5 m) and geometry conventions, but no DoA accuracy figure and no wall/TV placement advice for end users.

### Cited Findings
- [DOC] "Operating distance | 0.3 m to 5 m"; geometry linear or square. — [DS](https://www.xmos.com/documentation/XM-014888-PC/html/modules/fwk_xvf/doc/datasheet/03_audio_pipeline.html)
- [DOC] "Fig. 3.3: Azimuth angle in linear configuration (note - 0 to 180 degrees only)"; square is shown full circle. — [UG §3.5.1](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_user_guide_v3.2.1.pdf)
- [DOC] Seeed: circular four-mic array "for 360° far-field voice capture up to 5 meters", with the mic inlet side facing the source. — [Seeed wiki](https://wiki.seeedstudio.com/respeaker_xvf3800_introduction/)
- [DOC] Loudspeaker guidance concerns the product's own (AEC-referenced) speaker: isolate it and place it "as far away as feasible". Tuning tests should consider "placing it near walls or corners, and placing objects in front of the microphones" (this is about AEC/mic level checks). — [UG ch. 6.2 and ch. 4](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_user_guide_v3.2.1.pdf)
- [DOC, Seeed staff] Keep "microphone openings and the area around the array... free from obstructions, covers, and nearby refl[ective surfaces]" (quote truncated in my fetch). — [issue #44](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/44)
- [USER] On a reSpeaker **Flex** (44.4 mm square, not our board), an own SRP-PHAT agreed with the chip's DOA_VALUE with median 2.0° and 84% of frames within 10°, four positions about 90° apart; per-position standard deviation of DOA_VALUE was 18-39° at 5 Hz polling. This is agreement, not accuracy against ground truth. — [R006](https://github.com/ElroyChenWI/respeaker-flex-bringup/blob/HEAD/logs/R006_srp_phat_doa_vs_xvf.md)
- [USER] Source at 30 cm, non-speech: share of readings within 35° of truth ranged from about 10% to 99% between identical runs. — [issue #44](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/44)

### Inferences
- A planar square array resolves front/back in azimuth (unlike linear) but cannot separate above from below the board plane. A TV and a person on the same bearing cannot be separated by azimuth.

### Gaps
- No vendor accuracy in degrees, no minimum angular separation, no beam width, no advice on wall distance or external noise sources such as a TV. The datasheet text I retrieved does not mention null steering.

## Q6. Two fixed beams at different azimuths

### Takeaway
The documented use is known, unchanging talker positions; gating then picks the higher speech energy. Auto-select behaviour between them is not otherwise specified.

### Cited Findings
- [DOC] "For situations where the speaker placements are known and will not change, the focused beams... can also be fixed". — [UG §3.5.1](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_user_guide_v3.2.1.pdf)
- [DOC] Gating: only one fixed beam active; the lower-energy one is muted (quote in Q4). — [UG](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_user_guide_v3.2.1.pdf)
- [DOC, Seeed staff] "to monitor sources at 0° and 180°: AEC_FIXEDBEAMSAZIMUTH_VALUES = (0, 3.14159265)". — [issue #44](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/44)
- [DOC] The firmware's selection hook `beam_selection` receives azimuths and spenergy per beam and can be replaced only by rebuilding firmware from XMOS sources. — [PG §5.2.7](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_programming_guide_v3.2.1.pdf)

### Inferences
- With two different azimuths, each beam can be tapped on its own (6,0 / 6,1 post-processed; 7,0 / 7,1 ASR with ASROUTONOFF=1), which lets the host choose. Gating, if on, would silence one of the two taps and defeat a host-side comparison. Whether gating affects the category 7 taps is undocumented.
- Gating chooses by speech energy, so a TV speaking in its beam can mute the caller's beam when the TV's energy is higher.

### Gaps
- Whether gating also acts on category 7 outputs, and whether it changes what auto-select does with the free-running beam.

## Q7. Firmware after 2.1.1 (to Dec 2026)

### Takeaway
No official release after USB 2.1.1 (Sep 2026) and no beam/DoA fix in it; the only newer item is an unofficial-grade beta 48 kHz 6-channel image posted by Seeed staff in an issue (14 Oct 2026).

### Cited Findings
- [DOC] USB changelog lists v2.1.1 as "(Current)"; its changes are Mute-button/GPI controls. — [USB readme](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/blob/master/xmos_firmwares/usb/readme.md)
- [DOC] Beam/DoA-related USB history: 2.0.6 added DOA_VALUE; 2.0.9 "Fixed restoration of saved fixed-beam settings after startup"; 2.0.10 "Decoupled DOA state tracking from the active LED effect"; 2.1.0 added AUDIO_MGR_OP_CH3..CH6 routing. — [same](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/blob/master/xmos_firmwares/usb/readme.md)
- [DOC] The repo ships `_v2.1.1_16k6ch.bin` and `_v2.1.1_48k2ch.bin`; there is no 48 kHz 6-channel image in the tree. — [repo](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/tree/master/xmos_firmwares/usb)
- [DOC, Seeed staff] "We have a beta firmware available that provides 48kHz, 6-channel USB audio." — [issue #40](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/40). [USER] the requester reported it working, with raw level 25-30 dB below XVF3000 and some popping.
- [DOC] 6-channel routing: CH1..CH6 (1-based); category 6 sources "0, 1: focused; 2: scanning; 3: automatic selection", category 7 = "AEC residuals or ASR beams"; "Routing changes the content of each channel, not the USB channel count or sample rate." — [python_control readme](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/blob/master/python_control/readme.md)
- [DOC, Seeed staff] Default map on v2.1.0_16k6ch: CH0 (8,0), CH1 (7,3), CH2-CH5 (1,0)-(1,3) raw mics (0-based host channels). — [issue #38](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/38)
- [USER] Clicks reported on v2.1.1_48k2ch were traced by the reporter to FFmpeg's macOS capture dropping buffers, not to the firmware. — [issue #39](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/39)
- [USER] On 6-channel firmware raw channels can read all zero until the ALSA capture switches/volumes are enabled with amixer. — [issue #22](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/issues/22)

### Inferences
- Upgrading beyond 2.1.1 is not an available remedy for beam/DoA behaviour. Per-beam software selection needs the 6-channel image, officially 16 kHz only.

### Gaps
- Build date, changelog and support status of the beta 48 kHz 6-channel image. XCore forum searches gave no answer on update rate or auto-select in fixed mode.
