# Spatial rejection of TV and background speech without a TV reference (state to December 2026)

Scope: extends `docs/research/2026-12-17-doa-beam-lock-review/analysis.md` (ha-friday, §2.2-2.3) and `2026-12-09-audio-antes-do-modelo-pesquisa.md` (§6g-6j); does not repeat them. Read-depth tags: **[full]** = text extracted and read in the relevant parts; **[page]** = web page read through a summarising fetcher; **[snippet]** = search result summary only (treat as a lead, not as evidence).

Bottom line: no published work found that measures "DoA consistency + speaker embedding" for TV rejection in a voice assistant. Published evidence supports direction as a feature or score fused with other evidence, and as a way to pick a beam or stream; it does not support a learned-direction hard gate when talker and interferer share a sector.

## 1. Fusion of direction and speaker embedding: what gains are published?

### Takeaway
Gains from spatial information joined with speaker embeddings are real in multi-channel verification and diarization, but they were measured with raw multi-channel features (8-15 mics, often oracle angles), not with one azimuth number from a 4-mic board. The one late score-level fusion found weighted the spatial score at only about 0.05 and the spatial embedding alone was worse than the voice embedding.

### Cited Findings
- **Multi-channel speaker verification with target direction** (Kataria, Zhang, Yu, Interspeech 2021) [full]. ResNet-34 embedding; 15-channel non-uniform linear array; sources in 0-180 degrees; static; one interferer; SIR 0/3/6 dB; target angle known in simulation (the authors say in practice it comes from face tracking or audio localisation). — [paper](https://www.isca-archive.org/interspeech_2021/kataria21b_interspeech.pdf)
  - EER on **real** multi-talker recordings: single-channel log-mel 19.3%; single-channel log-power-spectrum 18.6%; + inter-channel phase 15.2%; + directional-power-ratio only 15.0%; + phase + directional power + angle features 14.1%; + speech enhancement 12.9%; + interferer location too 12.6%. — same source
  - Same order, **replayed** multi-talker: 28.4 / 25.0 / 22.2 / 22.1 / 18.1 / 17.7 / 17.5%. **Simulated** multi-talker: 24.9 / 21.5 / 19.9 / 20.0 / 16.9 / 16.4 / 16.3%. — same source
  - Contrastive fine-tuning of the fused system: simulated multi-talker 16.9 -> 15.5%. Headline "36% relative EER reduction on real recordings" is against the single-channel log-mel baseline. — same source
  - The paper's own caveat: in one cleaner condition (SIR 6, SNR 15) directional features were worse than plain spatial features; concatenation is suboptimal; robustness to wrong location information is left as future work. — same source
- **Speaker + spatial embedding diarization** (Wang et al., Interspeech 2022, AliMeeting, 8 channels, 2-4 speakers per meeting) [full]. Spatial "s-vector" = energy across look-direction beamformers. Late fusion of similarity matrices `A = a*A_x + (1-a)*A_s`, with `a` = 0.95 on the x-vector after tuning. DER: s-vector alone 17.13 (5.14 ignoring overlap); x-vector 13.81 (0.87); fused 13.45 (0.57). The "34% relative improvement" is 0.87 -> 0.57 with overlap ignored; with overlap scored it is only 13.81 -> 13.45. The authors say individual spatial embeddings are not robust for clustering. — [arXiv 2209.12002](https://arxiv.org/pdf/2209.12002)
- **Joint speaker-location online clustering** (arXiv 2107.09321) [full]. SRP-PHAT + directional-mic array, real meetings of 3-6 people, about 5% of speakers move seat: DER 23.17% (x-vector online) -> 6.11% with spatial information (the two systems may differ in more than the spatial term). A move is declared when the angle between a segment and the speaker's stored location exceeds a threshold `Td`, and the stored location is updated with the speaker. — [arXiv](https://arxiv.org/pdf/2107.09321)
- **Acoustic-geometry front end for device-addressed speech** (SAS, Attention Labs, arXiv 2604.08412, April 2026) [full]. Beamformer "localises the dominant speech source ... and suppresses off-axis interference (television audio ...)", >=2 mics, no learned parameters, feeds a classifier and an interaction-history stage. — [arXiv](https://arxiv.org/pdf/2604.08412)
  - Ablation (audio+video, tau 0.70): removing beamforming F1 0.95 -> 0.81; on TV-active sessions 0.91 -> 0.74, versus 0.97 -> 0.94 without competing sources. — same source
  - TV-active false-trigger rate is still 7.8% at tau 0.70 (2.1% baseline); 3.4% at tau 0.82 with 6 points of recall lost. — same source
  - Caveats: internal proprietary 60 h set, unaudited; array geometry and suppression angle not given; RT60 > 0.6 s not tested; single-mic F1 0.84 is presented as 11 points below "multi-microphone baseline" although the audio-only multi-mic F1 reported is 0.86. No speaker embedding in the system. — same source
- **Direction vs vision for "who is speaking"** (BEARING, arXiv 2611.31735, November 2026, tabletop arrays) [full]. On AMI training utterances the measured direction names the true speaker about 70% of the time. Reliability-weighted fusion of direction and visual active-speaker detection equals vision alone where all speakers are visible; direction adds value for off-camera speakers. — [arXiv](https://arxiv.org/pdf/2611.31735)
- **Related, already in background notes:** keyword-anchored target extraction without enrollment (WakeCue-ASR, arXiv 2611.19844) uses no direction; it argues wake-word segments are short and often contaminated by competing speech. [snippet + skim] — [arXiv](https://arxiv.org/pdf/2611.19844)

### Inferences
- None of the large gains is transferable as a number: they use IPD/angle features inside the embedding network on raw channels. A product that only reads azimuth and per-beam speech energy from a DSP can do **late score fusion** at most.
- With a voice gate already working on follow-ups, the marginal value of direction is where the embedding is weak: very short turns (<1.5 s), unenrolled household members, and TV voices that score near the threshold. None of the papers measures that case.
- **Bearing on (a)/(b)/(c):**
  - (a) choose the beam: supported by Amazon's SIR selector and Apple's stream selection (sections 3 and 5); lowest risk if the choice is revisable per utterance.
  - (b) soft score with the embedding: supported in direction by Kataria and Wang et al.; the published weight on spatial evidence is small; no calibrated far-field-TV numbers exist, so it must be fitted and measured locally.
  - (c) hard gate: only SAS reports a cascade where audio rejected spatially never reaches the classifier (its text also says spatial features "inform" stage 2), with an unspecified geometry and no same-sector test. Door and TV in one sector plus 179-degree calibration spread argue against (c).
  - Recommendation (inference): keep (a) revisable; log the angle as a feature next to the speaker score ("shadow" of (b)) before letting it act; do not build (c).

### Gaps
- No paper found that reports EER/false-accept for wake-or-follow-up direction consistency fused with ECAPA/x-vector for device-directed speech.
- No published curve of gain versus talker-interferer angle for embedding + DoA fusion on a 4-mic circular or square array.

## 2. Turn-level spatial consistency ("same place as the wake word"): who uses it, tolerance, failure rate?

### Takeaway
No source found publishes a tolerance in degrees or a failure rate for rejecting follow-ups by direction in a consumer voice assistant. Spatial consistency appears as a preference (keep processing the wake zone, or keep a per-speaker location that may move), not as a documented rejection gate.

### Cited Findings
- Patent US 11437020 ("spatially selective wake-up word recognition"): after a wake word is detected from an acoustic zone, the system may preferentially target that zone for subsequent ASR. [snippet] — [patent](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/11437020)
- Amazon's device-directed follow-up classifier uses acoustic and ASR-derived features, not direction: EER 5.2%. — [arXiv 1808.02504](https://arxiv.org/pdf/1808.02504) [snippet]
- Apple's follow-up device-directed detector (LLM over ASR text/confidence + acoustics) reports 20-40% fewer false accepts at 10% false rejects versus follow-up-only modelling; no spatial input described. [snippet] — [Apple ML](https://machinelearning.apple.com/research/device-directed)
- Meeting diarization with a movement threshold `Td` treats "same speaker, farther than Td" as a move and updates the location, rather than rejecting. [full] — [arXiv 2107.09321](https://arxiv.org/pdf/2107.09321)
- Direction consistency as a training reward/verification signal (not a gate) appears in BEARING. [full] — [arXiv 2611.31735](https://arxiv.org/pdf/2611.31735)
- Local measurement (not literature): wake-time lock vs long-term caller prior differed by a median 39 degrees, over 30 degrees in 56% of 80 wakes; re-aims fired on about 0.5 s of evidence and only 8 of 31 were followed by a turn. — `docs/research/2026-12-17-doa-beam-lock-review/analysis.md` §1.2, §1.4

### Inferences
- With those local numbers, a "follow-up must be within +/-30 degrees of the wake direction" gate would plausibly reject a large share of genuine turns (the 56% figure compares a lock with a long-run prior, not two turns of one conversation, so it is not the same quantity). The quantity to measure first is within-conversation angle change on turns the speaker gate accepted versus rejected.
- Consistency is more trustworthy as positive evidence (same angle -> raise the score) than as negative evidence (different angle -> reject): people move, reflections produce secondary peaks, and short words give few readings.

### Gaps
- No vendor (Amazon, Google, Apple, Sonos) documentation found that states a follow-up direction tolerance or its failure rate. Targeted patent searches found none; a claims-level patent search was not done.

## 3. Unsupervised learning of stationary interferers from long-term direction statistics

### Takeaway
The idea is used (Amazon beam selector, Amazon media detection, a per-sector threshold patent), but sources do not publish how much data, what decay, or how a moved device is detected. The only concrete numbers found are a one-minute count window with time-out restore (patent) and a camera-array registration study showing that online-learned directions can be worse than none for the first minute.

### Cited Findings
- **Amazon SIR beam selector** (Zhang, Kristjansson, Hilmes) [full]: per-frame subband SIR for each fixed beam (computed before adaptive noise cancelling, smoothed energies), top beams counted; beams chosen "frequently and constantly" are the learned source set, which only **constrains** the classic SNR selector. "Neither a calibration signal nor prior knowledge" needed. No history length, forgetting factor, moved-device handling, reflections or same-direction discussion in the paper. — [paper](https://cdn.amazon.science/da/c2/71f5f9fa49f585a4616e49d52749/sir-beam-selector-for-amazon-echo-devices-audio-front-end.pdf)
  - Results (internal data, loudspeaker-played "Alexa" at various positions, household appliances, >10,000 utterances per condition): beam-selection accuracy +52.51% (clean) / +62.20% (noisy) relative; wake-word FRR relative improvement during playback from 23.37% (volume 3) falling to 8.67% (volume 7); appliances 8.65-15.31%; overall 12.49% FRR, 15.73% WER. The learned set includes all sources, not only interferers. — same source
- **Amazon media detection** [page]: CNN on log filter-bank energies plus inter-mic arrival-time cross-correlations (7-mic Echo Dot); location helps separate moving sources (people) from stationary ones (media); media recognition +8% to +37% depending on audio type; speech-only 76% vs 68% baseline, "other" 75% vs 62%. Training: 311 h (12% media) + 67 h simulated. No analysis window given. — [blog](https://www.amazon.science/blog/how-alexa-is-learning-to-ignore-tv-radio-and-other-media-players)
- **Per-direction wake threshold, US 11948569 B2** [page, first ~40% of the patent text; assignee not verified]: the circle is split into sectors, each with its own wake threshold and noise threshold; near-miss sounds (below wake, above noise threshold) are counted per sector over a period (example: one minute); past a count, that sector's wake threshold is raised (example +150%); it reverts if nothing is heard from that sector for a set time; other sectors do not block the reset. No handling of a moved device found in the part read. — [patent](https://patents.google.com/patent/US11948569B2/en)
- Related titles that infer "angular sections without wake words = noise": US 11810564 / US 11308959. [snippet] — [US11810564](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/11810564)
- **Cost of learning directions online** (BEARING, AMI meetings, array-camera registration learned from the stream) [full]: after 1 min, 78% of anchors map a direction to the wrong face (only 2-3 people have spoken) and fused speaker recall drops to 40%, below vision alone (60%); 65% at 5 min, 72% at 10 min (70% offline). — [arXiv](https://arxiv.org/pdf/2611.31735)
- Sonos US 10475449 B2 suppresses wake words coming from its own networked playback devices (which check their content for the wake word); one option is a listening null toward the playback device. It relies on a cooperating player, not on learned statistics. [snippet] — [patent](https://patents.google.com/patent/US10475449B2/en)

### Inferences
- A safe passive design (not published as such): histogram only over audio with an independent TV label (voice-gate rejected, or no wake/turn followed), exponential forgetting over days, require a peak to be concentrated (circular variance) before use, and compare a short-window histogram against the long one (for example by earth-mover or KL distance) to flag a moved device and reset. These are engineering proposals with no literature numbers behind them.
- The TV-on/off state is available in this home without touching audio references; conditioning the histogram on it (on minus off) is a cheap way to separate the TV from other fixed sources. It would not separate TV from door callers in the same sector.
- A 20 s calibration with 179-degree spread suggests the board's direct-path estimate for the TV is not single-peaked at all; long-term counting will then learn a broad or multi-peak distribution, which should reduce its weight automatically rather than be forced into one angle.

### Gaps
- Data needed, decay constant and moved-device detection: nothing published found. Bose patents on this: none found.

## 4. Beam-energy ratios (on-beam vs off-beam / blocking matrix / GSC) as near-talker or TV detector

### Takeaway
Energy ratios work in modest reverberation but degrade because the blocking path leaks the target; no source found measures such a detector against a nearby TV in a living room. Local offline data already showed per-beam SNR beats inter-beam contrast.

### Cited Findings
- In reverberant rooms the blocking ability of a delay-and-subtract blocking matrix is limited and target speech leaks into the reference; complete target rejection is "almost impossible". [snippet] — [MaxNSR blocking matrix paper](https://www.researchgate.net/profile/Lin-Wang-277/publication/277723771_Noise_Power_Spectral_Density_Estimation_Using_MaxNSR_Blocking_Matrix/links/56a216bd08ae984c449bf0d2/Noise-Power-Spectral-Density-Estimation-Using-MaxNSR-Blocking-Matrix.pdf)
- A dual-microphone method combines a beam-to-reference energy ratio per time-frequency bin with a direct-to-reverberant ratio for target detection in distant-talking scenes, noting traditional GSC does not converge well under strong reverberation. [abstract/snippet only] — [Speech Communication 2015](https://www.sciencedirect.com/science/article/abs/pii/S0167639315000606)
- Amazon uses the primary-to-reference smoothed energy ratio (beam SIR) to locate sources, not to decide near/far or talker/TV. [full] — [SIR paper](https://cdn.amazon.science/da/c2/71f5f9fa49f585a4616e49d52749/sir-beam-selector-for-amazon-echo-devices-audio-front-end.pdf)
- Local offline study (324 events): listen-beam SNR AUC 0.88, listen-minus-auto SNR difference 0.78; on 50.7 h of ambient replay the best extra condition cut false activations only 0.51 -> 0.32/h at 10% word loss. — `2026-12-09-audio-antes-do-modelo-pesquisa.md` §6h-6i

### Inferences
- A device about 1 m from the TV puts the TV in its direct-path region, often nearer and louder than the talker; "high on-beam/off-beam ratio = near talker" then also describes the TV. A ratio can at best say "energy comes from sector X", which adds nothing over azimuth.
- XVF beam energies are post-processing outputs of adaptive beams; their ratio is not a calibrated blocking-matrix output, so no literature threshold applies.
- A soundbar adds a second, extended source near the screen; off-beam energy rises with TV level, so ratios are level-dependent and should be features, not thresholds.

### Gaps
- No measured reliability (ROC) for energy-ratio TV/talker detection with soundbars or close interferers found.

## 5. Known failures and what authors do then

### Takeaway
The documented answers to reflections, co-located sources and ambiguity are: add another modality, exclude a user-set range, do nothing when two directions disagree, carry several streams/peaks and let a recogniser choose, or use a non-directional cue. None recommends forcing a single direction.

### Cited Findings
- **Reflections / device near a surface** (Echo Show 10): wall reflections, including from behind the device, competing talkers and noise can stop beam selection from finding the talker. Remedies: fuse sound localisation with computer vision; ignore sounds outside a customer-set range of motion; do not move when localisation cannot resolve two very different directions. No failure rates published. [page] — [blog](https://www.amazon.science/blog/the-science-behind-echo-show-10)
- **Do not commit to a direction** (Apple HomePod): blind source separation into several streams plus a mask-based beamformer; the "Hey Siri" detector scores all streams and the best goes to ASR; no DoA used for selection. Competing-talker condition: false rejects improved by 29.0 points (absolute) over mask-based noise reduction, 30.3 over the baseline DSP; relative WER improvement about 61%. Selection depends on the trigger phrase, so it does not extend to trigger-less follow-ups. 6 mics. [page] — [Apple ML](https://machinelearning.apple.com/research/optimizing-siri-on-homepod-in-far-field-settings)
- **Interferer in the same sector** [full]:
  - Spatially guided extraction (arXiv 2611.01757, IEEE TASLP, November 2026): with speakers within 10 degrees a DoA cue "cannot unambiguously identify the target" (results omitted as not computable); a relative distance cue ("closer"/"farther") picks the correct speaker in 98.4-100% of simulated two-speaker mixtures (T60 random, 4 and 2 mics, ULA; SI-SDR 9.0-13.5 dB at gap <=10 degrees vs 11.4-14.4 dB above 90 degrees). It needs a trained multi-channel network. — [arXiv](https://arxiv.org/pdf/2611.01757)
  - BEARING on AVDIAR: direction-only speaker attribution recall 59% [95% CI 40-72] when concurrent speakers are within 15 degrees, 75% at 15-30 degrees; vision 95%. Keeping only the strongest peak gives 35% in the co-located bin versus 59% with one peak per concurrent speaker. — [arXiv](https://arxiv.org/pdf/2611.31735)
- **Beam-width trade-off:** DoA+beamwidth-conditioned extraction (arXiv 2507.20926, simulated) suppresses sources outside a chosen 15/30-degree-class sector; by construction it keeps whatever shares the sector. [skim] — [arXiv](https://arxiv.org/pdf/2507.20926)
- **Exclusion zone cost:** a voice-assistance patent notes that beamforming away from the TV also ignores a user standing between the TV and the assistant. [snippet] — [US 11295744](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/11295744)
- **Early reflections** can mislead source localisation; one patent dereverberates (linear prediction) before localising. [snippet] — [US 11483644](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/11483644)
- **TV speech looks device-directed** to non-spatial features: SAS's most common false trigger is TV dialogue with question prosody; remedy is a higher threshold or auxiliary signals. [full] — [arXiv](https://arxiv.org/pdf/2604.08412)

### Inferences
- Azimuth-only rules cannot separate TV from a talker at the door in the same sector; the discriminators left are voice identity, level/reverberance (distance) and behaviour over time (the TV is continuous and tied to TV-on).
- For phantom sources (stereo/soundbar), the estimate can sit anywhere between channels and jump with programme content; this is consistent with a failed calibration but was not measured by any source found, and not verified locally.

### Gaps
- No measured DoA error data for soundbar/stereo phantom images or a smart speaker against a wall was found.

## 6. 2025-2026 work (LLM voice agents, full-duplex assistants) that gates on direction

### Takeaway
Direction-based gating is rare in 2025-2026 voice-agent work: SAS is the one device-addressed system found with a spatial first stage; others feed direction to a model as a prompt or condition extraction on it, or ignore space entirely.

### Cited Findings
- SAS (April 2026): spatial stage + classifier + interaction history; <150 ms, <20 MB on Cortex-A72. The largest ablation effect was the **history** stage (F1 0.95 -> 0.57), larger than beamforming (0.95 -> 0.81). [full] — [arXiv](https://arxiv.org/pdf/2604.08412)
- BEARING (November 2026): measured direction as a visual prompt and verifiable reward for a multimodal LLM; addressee accuracy moves only about 2 points with direction; no method exceeds a zero-shot 27B model on addressee detection. [full] — [arXiv](https://arxiv.org/pdf/2611.31735)
- JoyAI-Talker (2026): full-duplex gating engine reporting false activations 0.10 with 0.85 resume rate under background speech; no direction input mentioned. [snippet, self-reported] — [arXiv 2608.01119](https://arxiv.org/pdf/2608.01119)
- Spatially conditioned extraction continues (arXiv 2611.01757, 2507.20926): audio front ends, not agent gates. — [2611.01757](https://arxiv.org/pdf/2611.01757), [2507.20926](https://arxiv.org/pdf/2507.20926)

### Inferences
- For a half-duplex home satellite, conversation-state evidence (did she just ask a question, how long since her answer, voice match) is likely worth more than azimuth; SAS's ablation points the same way, on its own unaudited data.
- A practical order (inference): 1) keep the speaker gate as the decider for follow-ups; 2) use direction only to choose/keep the beam, releasing to DSP auto-select when evidence is thin; 3) log per-turn angle, angle delta from wake, TV state and speaker score; 4) after a few weeks, test offline whether angle delta or TV-sector membership adds AUC over the speaker score on short turns; 5) add it as a soft term only if it does. No hard gate, no new user setting.

### Gaps
- No full-duplex LLM assistant found that rejects speech by direction with published false-accept/false-reject numbers on TV audio.
- Not searched exhaustively: Google (Look and Talk is camera-based, not checked here), Bose, non-English patent literature.
