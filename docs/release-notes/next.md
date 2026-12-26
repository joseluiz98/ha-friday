<!-- DRAFT. The version is not decided: the release owner chooses it from all merged changes (docs/releasing.md),
     renames this file to vX.Y.Z.md and replaces each X.Y.Z. Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: the satellite listens with less processor time (draft)

The satellites with a Raspberry Pi 3 use less processor time for the wake word.

## Behaviour changes

- **The wake word runs its feature models in LiteRT on the satellites.** The decision of the wake word does not change. If LiteRT cannot load or gives other numbers, the satellite keeps the old way, and it prints one line. The gain and the level of the audio also run in numpy on the Pi, with the same bytes. (feature models, branch `feat/litert-feature-models`)

- **The satellite uses less processor time for its network checks.** A quick check runs each minute: one `nmcli`, one route read and one ping. The full check (three pings and the recovery) runs only when the network is not at rest. The network sensors in Home Assistant are read again only when they can have changed, and at least every 5 minutes. The outcome for the owner does not change, except that a change that shows in neither the route table nor the local addresses can reach Home Assistant up to 5 minutes late. (branch `perf/satellite-cheap-checks`)

## House side

None.

## Known limits

- The MK2 has two listening processes. It was not measured with this change.

## Promotion gate (stable)

The gate runs on an alpha satellite for 48 h before the promotion.

- [ ] **The feature models run in LiteRT.** Pass: the satellite log has `{"wake_engine": "litert"}` after each start, no line `{"wake_engine": "onnx"}` in the 48 h, no `overrun` line in the same log, and the wake word answers as before in the same rooms. A satellite with a listening beam has two listening processes: both must print `litert`.
- [ ] **The network check is quiet when the network is well, and it reacts when the network fails.** Pass: with a healthy network, the journal of `friday-netwatch` has no line in 10 minutes. With the router's Wi-Fi off for 3 minutes, the journal has the JSON line of the complete check, the ring turns red, and it goes back to normal by itself when the Wi-Fi returns.
