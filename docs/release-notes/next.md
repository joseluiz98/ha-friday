<!-- DRAFT. The version is not decided: the release owner chooses it from all merged changes (docs/releasing.md),
     renames this file to vX.Y.Z.md and replaces each X.Y.Z. Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: the satellite listens with less processor time (draft)

The satellites with a Raspberry Pi 3 use less processor time for the wake word.

## Behaviour changes

- **The wake word runs its feature models in LiteRT on the satellites.** The decision of the wake word does not change. If LiteRT cannot load or gives other numbers, the satellite keeps the old way, and it prints one line. The gain and the level of the audio also run in numpy on the Pi, with the same bytes. (feature models, branch `feat/litert-feature-models`)
- **The listening processes do not load scikit-learn.** The wake word verifier runs from a copy with its weights, read with numpy. The first start after the update converts each verifier once, about 10 s each. The wake decision does not change. Measured on one MK1 satellite (bench): about 70 MB less private memory in each listening process (124 MB before, 54 MB after). (branch `perf/satellite-light-verifier`)
- **When memory runs out, the satellite stops the upload or the listening beam before the voice.** The voice program has a low kernel memory score, the listening worker and the voice learning a higher one, and the upload of the recordings the highest. The upload no longer has a 150 MB limit, which had no effect. The listening worker, the second listening process, also runs with a lower processor priority. (branch `fix/satellite-memory-priority`)
- **A factory reset deletes the verifiers of all words.** Before, it left the verifiers of the extra words on the card. The reset now deletes every `*_verificador.pkl` in the models folder, their backup copies (`.anterior`, `.bak.*`) and temporary copies, and the copies that load them.
- **The satellite uses less processor time for its network checks.** A quick check runs each minute: one `nmcli`, one route read and one ping. The full check (three pings and the recovery) runs only when the network is not at rest. The network sensors in Home Assistant are read again only when they can have changed, and at least every 5 minutes. The outcome for the owner does not change, except that a change that shows in neither the route table nor the local addresses can reach Home Assistant up to 5 minutes late. (branch `perf/satellite-cheap-checks`)

## House side

None.

## Known limits

- A real lack of memory was not provoked on a satellite. The kernel order is set, but was not tested on a Pi.
- The MK2 has two listening processes. It was not measured with this change.

## Promotion gate (stable)

The gate runs on an alpha satellite for 48 h before the promotion.

- [ ] **The feature models run in LiteRT.** Pass: the satellite log has `{"wake_engine": "litert"}` after each start, no line `{"wake_engine": "onnx"}` in the 48 h, no `overrun` line in the same log, and the wake word answers as before in the same rooms. A satellite with a listening beam has two listening processes: both must print `litert`.
- [ ] **The network check is quiet when the network is well, and it reacts when the network fails.** Pass: with a healthy network, the journal of `friday-netwatch` has no line in 10 minutes. With the router's Wi-Fi off for 3 minutes, the journal has the JSON line of the complete check, the ring turns red, and it goes back to normal by itself when the Wi-Fi returns.
