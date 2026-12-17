# Evolution

Ideas that the owner deferred, or that need a test before they ship. A decided change that only needs to be built is **Planned** in its how-it-works page, not here (owner, 17/12). Each row points to a document with the full proposal and the test that must pass before the idea ships.

| Idea | Why it waits | Owner decision | Detailed document |
|---|---|---|---|
| Growth of learned voices (AutoVoice Learning) | Learned voices ship first with a nightly rebuild only. Growth needs a non-regression test first. | Deferred (owner, 17/12) | [learned-voice-growth.md](learned-voice-growth.md) |
| Beam lock (DoA) built again from the literature, and the TV sector evaluated again | Measured on the MK2 (17/12): the lock and the re-aim differ from the literature in ways that can lock on the TV. The lock on the listen direction is kept on branch `feat/doa-lock-fallback`. | Deferred (owner, 17/12) | [direction-of-arrival.md §9](../how-it-works/direction-of-arrival.md#9-open-items) |

Rule: a new deferred idea gets a row here and its own document in this folder, in the same PR.
