# Direction of the wake-word talker with a small array, and steering a beam from it (literature to December 2026)

Extends `docs/research/2026-12-17-doa-beam-lock-review/analysis.md` §2 (repo ha-friday); its sources are not repeated.
Marks: **[full]** text read; **[abstract/snippet]** only an abstract or search summary seen; **[computed]** my own calculation (inference, not a source).

## 1. Window alignment: restricting DoA to the keyword

### Takeaway
Published keyword-aware localization uses the keyword to choose or weight frames (phone alignment, masks) or to choose which separated stream to keep. I found no published number for "keyword boundaries versus fixed window" with a plain DoA estimator.

### Cited Findings
- Sivasankaran, Vincent, Fohr (Interspeech 2018) **[full]**. Conditions: simulated rooms 3 to 9 m, T60 0.3 to 1 s, **2 microphones 10 cm apart**, one interfering talker at SIR 0 to +10 dB, speech-shaped noise in training (SNR 0 to +15 dB; dev 0 to +30 dB), talker distance 0.5 to 5.5 m, test direct-to-reverberant ratio −40 to +12 dB (mean −6 dB), 1.5 s analysis (15 frames), gross error = more than 5° off. Gross error: GCC-PHAT 50.6%; CNN without target cue 58.6%; keyword-derived phoneme spectrum 29.4%; best estimated mask 26.5%; oracle identifiers roughly 5.6 to 18%. — [paper](https://www.isca-archive.org/interspeech_2018/sivasankaran18_interspeech.pdf), [HAL](https://hal.science/hal-01817519)
- Apple's voice-trigger detector produces both a score and a phone-level **alignment** of the trigger phrase (HMM decoder over 18 keyword phones + silence + other), run separately on each of 4 front-end channels **[full]**. — [Higuchi et al., arXiv 2309.16036](https://arxiv.org/pdf/2309.16036)
- An Amazon trigger-word beam selection patent scores every beam per frame and picks the beam with the highest trigger score (single frame or aggregate over a configurable window). Its detector outputs a window covering the 750 ms before the score peak **[full, grep only]**. — [US10304475B1](https://patents.google.com/patent/US10304475B1/en)

### Inferences
- With an exact end time `t_end` and a word of about 0.5 s, the natural window is `[t_end − 0.6 s, t_end − 0.0 s]`, not a 1.5 s window ending later. Frames after `t_end` belong to the request or to another source. Add the DoA stream's own latency (a scanning beam reports the past with a lag): estimate that offset once from recorded onsets and shift the window by it. No source gives this number.
- With only (azimuth, energy) samples, the paper's mask cannot be reproduced. The nearest substitute is time gating by the keyword window plus energy above the pre-word floor. Energy that was already there before the word at the same azimuth marks a standing source (TV); subtracting it is a crude "target mask".

### Gaps
- No ablation of "keyword-aligned window vs fixed window" found. Sivasankaran's gain is from knowing *what* was said, not from trimming the window, so it must not be quoted as an alignment gain.
- No published minimum word length for reliable DoA; the 0.5 s case is not studied in what I found.

## 2. Aggregating few noisy estimates; onset dominance

### Takeaway
The one direct comparison found favours taking the most confident frame (max pooling) over averaging; histogram/mode pooling is the usual robust choice in classical multi-frame localization. Onset dominance is well motivated physically, but I found no experiment comparing the first and later frames of one word.

### Cited Findings
- Max over frames of the per-frame DoA posterior "worked better than averaging individual DOA estimates across all frames" (no size of the difference given), conditions as in §1 **[full]**. — [Sivasankaran 2018](https://www.isca-archive.org/interspeech_2018/sivasankaran18_interspeech.pdf)
- Classical circular-array localization builds a smoothed histogram of local estimates over a block of frames; spurious estimates of low count have little effect on the decision **[snippet]**. — [Pavlidi, Puigt et al., ICASSP 2012](https://www-lisic.univ-littoral.fr/~puigt/Publications/dpmpagam_ICASSP_2012.pdf), [TASLP 2013](https://www-lisic.univ-littoral.fr/~puigt/Publications/dpagmpam_IEEE_TASLP_2013_final.pdf)
- Direct-path dominance at onsets: a 2026 preprint detects onsets and uses only them, citing the precedence effect **[full, partly read]**. Its RMSE table (simulated, static sources, T60 0.2/0.4/0.6/1 s, no added noise): onset method 0.82 / 1.41 / 2.52 / 2.16°, all-signal MCC-PHAT 1 / 1 / 1 / 1°; at 40 dB SNR: 0.82 / 1.29 / 1.73 / 0.82° vs 2.16 / 1 / 1.29 / 1.73°. **No consistent advantage for onsets in that table.** — [arXiv 2604.01524](https://arxiv.org/html/2604.01524)
- An onset-based direct-path test is also used by Wang & Lu for linear arrays; transient noise contaminates the onset test **[abstract]**. — [arXiv 1904.06648](https://arxiv.org/abs/1904.06648)
- When several front-end channels are **averaged** inside a wake-word model, noisy-condition false rejects got worse than channel selection (10.7% vs 6.75%) and recovered (7.12%) once the max-score channel was marked (see §6). This is channel pooling, not time pooling. — [arXiv 2309.16036](https://arxiv.org/pdf/2309.16036)

### Inferences
- Candidate rules for N = 3 to 25 samples (0.5 s at 6 to 50 Hz), from weakest to strongest: (a) max-energy sample: one reflection or one TV burst decides; (b) energy-weighted circular mean: biased to the midpoint when two sources are present, so it can point where nobody is; (c) circular median: tolerates fewer than half outliers, but still picks the dominant source; (d) **energy-weighted mode** (best ±20 to 30° window, then weighted circular mean inside it) with an explicit share threshold: recommended.
- A scanning beam's sequence is not a set of independent measurements: it lags and holds. Consecutive identical azimuths should not count as independent evidence; require a minimum time span as well as a sample count.
- Proposed decision rule (inference, to be validated on logged data):
  1. Window: keyword only (§1), shifted by the measured beam latency.
  2. Keep samples with energy > max(0, k × pre-word floor).
  3. Down-weight azimuths that held energy in the 1 to 2 s before the word, or match a known static source.
  4. Weight = energy (optionally sqrt or capped, so one burst cannot dominate); optional onset bonus on the first third of the word.
  5. Cluster: window ±25°. Lock only if the window holds ≥ 70% of the weight, ≥ 3 samples and ≥ 150 to 200 ms of span; otherwise no lock.
  6. At 6 Hz a 0.5 s word gives about 3 samples, so this rule will often abstain; raising the poll rate matters more than the choice of estimator.
- Onset weighting: keep it as a tunable option and test it; the literature does not settle it for a 0.5 s word.

### Gaps
- No published comparison of circular median, circular mean, energy weighting and mode on short utterances.
- No study of first-versus-later frames of a word under reverberation at utterance level.

## 3. Cost of a beam pointed 15 to 60 degrees off; "no lock" versus "30 degrees off"

### Takeaway
On an ideal model of a 4-mic array of 45 to 70 mm, 15° off costs ≤ 0.6 dB and 30° costs about 0.6 to 2.3 dB (up to about 4.6 dB at 4 kHz); from 45° the loss is large for a superdirective beam. A 30° error is tolerable; 60° or more is not.

### Cited Findings
- **[computed]** Far-field, free-field plane wave, square 4-mic array (mics at 45/135/225/315°), loss of talker level relative to on-axis, power-averaged over 300 to 4000 Hz (flat weighting) and over look directions 0/15/30/45°. DS = delay-and-sum; SD = superdirective (diffuse-noise MVDR, diagonal loading 0.01 to 0.1). Range is DS to SD (loading 0.01).

| Offset | 45 mm diameter | 66 mm | 70 mm | 4 kHz only, 66 mm |
|---|---|---|---|---|
| 15° | 0.1 to 0.4 dB | 0.3 to 0.5 dB | 0.4 to 0.6 dB | 0.9 dB |
| 30° | 0.6 to 1.7 dB | 1.2 to 2.1 dB | 1.3 to 2.3 dB | 3.8 to 4.1 dB |
| 45° | 1.2 to 3.9 dB | 2.4 to 4.9 dB | 2.7 to 5.1 dB | 10 to 11 dB |
| 60° | 2.0 to 6.9 dB | 3.7 to 8.4 dB | 3.9 to 8.7 dB | 17 to 21 dB |

- Superdirective designs are very sensitive to microphone mismatch, especially small arrays at low frequency **[abstract/snippet]**. — [Doclo & Moonen](http://www.uni-oldenburg.de/fileadmin/user_upload/mediphysik/ag/sigproc/download/papers/doclo/icassp2006a.pdf)
- MVDR-type adaptive beamformers can attenuate the target itself when the steering vector is wrong **[snippet]**. — [US9525934](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/9525934)
- Multi-look study (6 mics, radius 35 mm): coarse look directions cause speech distortion or an "off-target" output when the talker is between looks; about 9% off-target cases with 4 looks 90° apart, i.e. a mismatch of up to 45° **[full]**. — [Yu et al. 2020](https://www.isca-archive.org/interspeech_2020/yu20_interspeech.pdf)
- XVF3800: the focused beams update slowly; the free-running beam is sensitive and also picks up noise; auto-select "will switch between beams rapidly in some circumstances"; speech energy is non-zero for probable speech but falls with noise, echo and reverberation; fixed beams can gate (mute) low-energy beams; no beam width is documented on this page **[full]**. — [XMOS user guide](https://www.xmos.com/documentation/XM-014888-PC/html/modules/fwk_xvf/doc/user_guide/03_using_the_host_application.html)

### Inferences
- The computed table is optimistic for level (no reverberation, no adaptive canceller, ideal mics) and does not describe the XVF3800's proprietary beamformer. In a reverberant room the diffuse field is picked up whatever the steering, so the level loss is smaller, while an adaptive canceller can make it larger by treating an off-beam talker as interference.
- With a known-slow free-running estimate and ±20 to 30° scatter, a lock 30° off costs about 1 to 2 dB broadband (more in consonant bands). Compare that with what "no lock" costs: the auto-select's switching, possibly to the TV. So 30° off is usually better than no lock **when a competing source exists**, and about neutral in quiet. A lock ≥ 60° off (the TV or a reflection) is clearly worse than no lock. The rule should therefore be judged on the rate of gross errors (> 45°), not on mean angular error.
- If the hardware's fixed beams run with gating on, a wrong lock can mute the talker, which is far worse than the dB table; check that setting.

### Gaps
- No measured WER or wake-word FRR versus steering error for a 4-mic 45 to 70 mm array found. No XVF3800 beam pattern published in what I read. Measure it: fixed beam at a set azimuth, talker or loudspeaker stepped in 15° steps, record SNR/WER.

## 4. How products and patents select and keep the beam

### Takeaway
The public pattern is: run the keyword detector on several beams/streams, pick the best-scoring one, and keep using it for that utterance, with smoothing or hysteresis against switching. I found no product document that says whether the choice persists across the dialog.

### Cited Findings
- Apple HomePod (2018), 6 mics: mask-based and source-separated streams are each scored by the "Hey Siri" detector; "the stream with the highest score is selected and sent to Siri". Competing-talker condition: 29.0% absolute false-reject improvement versus mask-based noise reduction and 30.3% versus the baseline DSP; WER relative improvements about 40/90/74/61% (reverberation only, playback, loud noise, competing talker). Retention time is not stated **[full]**. — [Apple ML Research](https://machinelearning.apple.com/research/optimizing-siri-on-homepod-in-far-field-settings)
- Apple (2023/24): first-pass model on 4 channels, the max-score channel goes to the larger second-pass model **[full]**. — [arXiv 2309.16036](https://arxiv.org/pdf/2309.16036)
- Amazon US10304475B1: beam chosen by trigger score; the selected beam changes only if the score difference exceeds a threshold ("hysteresis ... to avoid rapidly switching") **[full, grep only]**. — [patent](https://patents.google.com/patent/US10304475B1/en)
- Amazon US9734822B1: the problem addressed is a correct beam at the start of an utterance being lost to a sudden noise mid-utterance. Wake-word and ASR confidence are fed back to the selector; re-selection may be deferred until a second or longer noise event suggests a real change of focal point (not a cough or passing car) **[full, partly read]**. — [patent](https://patents.google.com/patent/US9734822B1/en)
- Amazon US11158335B1: a new candidate beam must persist: hysteresis delay "for example 1-10 seconds"; a related hangover timer example of 100-200 ms; the output is the beam with most entries in the recent queue (mode over time) **[full, partly read]**. — [patent](https://patents.google.com/patent/US11158335B1/en)
- Intel US11380326B2: first try a general beamformer for the wake word; if it fails, fix a beam and test again **[snippet]**. — [patent](https://patents.google.com/patent/US11380326B2/en)
- Sonos US10051366: several beams, those with speech are checked for the wake word, one final beam containing it is used **[snippet]**. — [patent](https://patents.justia.com/patent/10051366)

Patent text describes what may be done, not what ships.

### Inferences
- "Keep for the utterance, re-select at the next wake word or clear evidence" is the defensible default. A lock held for a whole conversation has no support in what I found.
- A mode-over-recent-frames plus minimum-hold design (US11158335) is directly implementable on an (azimuth, energy) stream.

### Gaps
- Nothing found on Xiaomi, Alibaba or Baidu (English search only; Chinese-language patent text was not searched). Nothing from Google on lock duration. No vendor states when an Echo or HomePod releases its beam after the request.

## 5. Follow-up turns: moving to a new or walking talker

### Takeaway
There is no published minimum-evidence rule for follow-up turns. The available ingredients are margin hysteresis, minimum hold time, noise-event deferral and device-directed speech detection.

### Cited Findings
- Margin hysteresis on beam score — [US10304475B1](https://patents.google.com/patent/US10304475B1/en); minimum hold (1-10 s) and queue mode — [US11158335B1](https://patents.google.com/patent/US11158335B1/en); deferred re-selection, using ASR/wake feedback — [US9734822B1](https://patents.google.com/patent/US9734822B1/en).
- The XVF3800's design is: free-running beam scans, a focused beam is switched to it and then updates slowly, to be fast on new talkers yet stable **[full]**. — [XMOS](https://www.xmos.com/documentation/XM-014888-PC/html/modules/fwk_xvf/doc/user_guide/03_using_the_host_application.html)
- Follow-up listening is handled as a device-directed speech detection problem (acoustic classification of whether speech is meant for the device), not by direction **[abstract]**. — [arXiv 2111.10639](https://arxiv.org/pdf/2111.10639)

### Inferences
- Move the beam only when all hold: (i) speech is in a follow-up window or the request (not during the device's own reply unless echo is well cancelled); (ii) a cluster ≥ 30° from the current beam has ≥ 70% of the energy weight for ≥ 0.6 to 1 s and ≥ 5 samples; (iii) it is not a known static source; (iv) energy at the current beam has dropped. Numbers are engineering proposals, not from the literature.
- Walking talker: follow small drifts continuously (slew-limit, for example accept steps ≤ 30° with shorter evidence) and require the strong evidence only for jumps.
- When evidence conflicts, release to auto-select instead of jumping to a second guess.

### Gaps
- No data on hysteresis values versus error rate for conversational follow-ups.

## 6. Multi-look / multi-beam keyword spotting with score fusion

### Takeaway
Running the wake word on several beams or streams with max-score selection gives large gains with competing talkers and small or no gains in quiet; a second beam also yields a direction estimate that comes from the keyword itself.

### Cited Findings
- Tencent multi-look KWS **[full; bar values read from Figure 3 by eye, approximate]**. Simulated 6-mic circle, radius 35 mm, T60 0 to 0.6 s (mean 0.3 s), up to 2 interferers, noise SNR 12 to 30 dB, Mandarin 4-syllable keyword, accuracy at 1 false alarm per 12 h. SIR < 6 dB: no front end about 12%, fixed multi-beam + mic about 39%, oracle-DoA enhancement + KWS about 65%, joint neural 4-look + mic 93.4%. SIR ≥ 6 dB: about 62% / 93% / 91% / 94.5%. No interferer: about 83% / 95% / 93% / 94.0%. — [Yu et al., Interspeech 2020](https://www.isca-archive.org/interspeech_2020/yu20_interspeech.pdf)
- Apple, false-reject % at 1 false accept per 100 h, in-house 6-mic smart speaker data (1,300 positives, 2,000 h negatives), 4 front-end channels **[full]**: — [arXiv 2309.16036](https://arxiv.org/pdf/2309.16036)

| System | quiet | noisy | medium playback | loud playback | overall |
|---|---|---|---|---|---|
| max-score channel, single-channel 2nd stage | 4.48 | 6.75 | 5.23 | 15.32 | 7.74 |
| all channels (TAC) | 2.25 | 10.7 | 3.78 | 12.46 | 7.20 |
| TAC + selected channel marked | 3.12 | 7.12 | 4.55 | 14.62 | 7.16 |

- Echo SIR beam selector: see the background file §2.1 (no new numbers).

### Inferences
- With a small model such as openWakeWord, the practical version is max-score fusion over 2 streams (auto-select and one other beam). Max over K streams raises false accepts, at most about K times (union bound), less when beams correlate, so re-tune the threshold at equal false-accepts per hour before claiming a gain. In the papers above the gain is measured at a fixed false-alarm rate.
- The score ratio between beams is a usable extra cue for the lock (the Amazon patent's idea): if one beam scores the keyword clearly higher, prefer the cluster nearest to that beam. This needs beams at known, different azimuths; it gives no help if both point at the same place.

### Gaps
- No published "1 beam vs 2 beams" result for a 4-mic array with openWakeWord-size models. The ICASSP 2020 fixed multi-look beamformer KWS paper ([DOI 10.1109/ICASSP40776.2020.9054538](https://api.crossref.org/works/10.1109%2FICASSP40776.2020.9054538)) was not read.
