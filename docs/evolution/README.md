# Evolution

Ideas that the owner deferred, or that need a test before they ship. A decided change that only needs to be built is **Planned** in its how-it-works page, not here (owner, 17/12). Each row points to a document with the full proposal and the test that must pass before the idea ships.

| Idea | Why it waits | Owner decision | Detailed document |
|---|---|---|---|
| Growth of learned voices (AutoVoice Learning) | Learned voices ship first with a nightly rebuild only. Growth needs a non-regression test first. | Deferred (owner, 17/12) | [learned-voice-growth.md](learned-voice-growth.md) |
| Beam lock (DoA) built again from the literature, and the TV sector evaluated again | Measured on the MK2 (17/12): the lock and the re-aim differ from the literature in ways that can lock on the TV. The word window and the release are in the code (22/12). The lock on the listen direction is on branch `feat/doa-lock-fallback`. The re-aim on a confirmed voice and a second fixed beam wait. | Deferred (owner, 17/12) | [doa-beam-lock-rebuild.md](doa-beam-lock-rebuild.md) |
| Continuous sound (TV, music) keeps a conversation open on a satellite with the cutoff at 0 | The cutoff that closes it also cuts long dictations. No rule separates the two yet. | Open (owner, 18/12) | [continuous-sound-cutoff.md](continuous-sound-cutoff.md) |
| Linearity test of the voice level (AGC) | MK1 measured with AGC (18/12). The MK2 run was not valid and must run again. | In progress (owner, 18/12) | [agc-linearity-test.md](agc-linearity-test.md) |
| Fixed roles for the XVF3800 channels | It needs the MK2 AGC result first. | Deferred (owner, 18/12) | [xvf3800-channel-roles.md](xvf3800-channel-roles.md) |
| Rehearsal of learned voices with the owner's history | It needs some days of v0.5.0. | Deferred (owner, 15/12) | [learned-voice-owner-rehearsal.md](learned-voice-owner-rehearsal.md) |
| Owner decisions open after v0.5.0 (night pass cost, labelling page pool, music after an alarm ramp, audio after the wake word) | Each item needs an owner decision. | Open (owner, 18/12) | [open-decisions-after-v0.5.0.md](open-decisions-after-v0.5.0.md) |
| Names and removals before 1.0.0, all in English | The settings, entities, screen names and announcement answers are in the code. The voice tools need a measurement. | Decided for `0.6.0` (owner, 26/12) | [names-before-1.0.0.md](names-before-1.0.0.md) |
| Equalizer on the satellite | It needs the final speaker of the MK2 and a live test. | Deferred, not in 1.0.0 (owner, 26/12) | [satellite-equalizer.md](satellite-equalizer.md) |
| Delete the old Portuguese setting names from `config.json` | A rollback must not reach a release before `0.6.0`. Those releases know only the old names. | Decided (spec 26/12) | [remove-old-setting-names.md](remove-old-setting-names.md) |

Rule: a new deferred idea gets a row here and its own document in this folder, in the same PR.
