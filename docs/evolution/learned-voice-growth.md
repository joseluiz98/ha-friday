# Growth of learned voices

**Status:** deferred (owner, 17/12). Not in v0.5.0.

## What it is

A learned voice (`voz_N`, AutoVoice Learning, [voice document §4.2](../how-it-works/voice-turns-and-identity.md#42-learned-voices)) learns from everyday turns, the same way an enrolled profile grows ([§4.1](../how-it-works/voice-turns-and-identity.md#41-profile-growth-people-with-guided-enrolment)).

In v0.5.0 a learned voice does not grow. The VM makes it again each night from its quiet-room windows of the last 30 days.

## Proposed rule

- A learned voice starts to grow only when it has 30 windows or more. A voice with fewer windows has a weak anchor.
- Anchor: the windows that made the voice. They have the same weight that the enrolment has in §4.1.
- A window teaches the voice only if its score ≥ learned-voice threshold (0.40) + 0.05.
- Weight: the same formula as §4.1, from the learned-voice threshold.
- Safety: the voice stays at cosine ≥ 0.95 from its anchor. The VM skips a window that breaks this limit.

## Non-regression test (required before it ships)

Run the Task 13 simulation two times: with growth and without growth. Use the same seeds.

- **Speakers:** far-field corpus `/srv/nobackup/corpora/mls_pt_farfield_v1/` on the VM. Use its enrol and test split.
- **Background:** MUSAN `/srv/recordings/corpora/musan/` with `tools/mix.py` (TV-like speech, babble, music and noise at 20, 10 and 5 dB SNR).
- **Days:** 40 or more simulated days, so that voices reach 30 windows and then grow.
- **Accept tables at the learned-voice threshold:**
  - same speaker (clean and each SNR);
  - other speakers;
  - TV-only.

Pass: with growth, no row is worse than without growth by more than the noise of the test. Same speaker must not drop. Other speakers and TV-only must not rise. Merges and splits must not rise.

Fail: growth stays out. Record the numbers in this document.

## History

- 17/12: proposed after the Task 13 re-run. Learned voices ship with threshold 0.40 and a nightly rebuild. Growth is deferred (owner).
