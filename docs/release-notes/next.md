<!-- DRAFT opened 26/12/2026. The version is not decided: the release owner chooses it from all merged changes
     (docs/releasing.md), renames this file to vX.Y.Z.md and replaces each X.Y.Z.
     Then write the title, the intro and the summary again. Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: satellites that listen with less processor time and memory (draft)

The satellites with a Raspberry Pi 3 use less processor time and memory to listen. The wake word threshold changes only when the room data
clearly point one way.

Measured on one Raspberry Pi 3 (bench, 14 real clips, both installed verifiers, complete listening loop): the loop went from 65% to 42% of one
core, and the private memory of the process from 131 MB to 65 MB. The highest score of the wake word in each clip was the same. With the gain of the
listening beam, one 80 ms frame went from 54.8 ms to 34.3 ms. Not measured on a satellite with two listening processes.

## Behaviour changes

- **She changes the wake word threshold only when the room data clearly point one way.** A move that is inside the noise of the nightly measure keeps the value, with no notice. (#123)
- **The wake word runs its feature models in LiteRT on the satellites.** The decision of the wake word does not change. If LiteRT cannot load or gives other numbers, the satellite keeps the old way, and it prints one line. The gain and the level of the audio also run in numpy on the Pi, with the same bytes. (#127, #128)
- **The listening processes do not load scikit-learn.** The wake word verifier runs from a copy with its weights, read with numpy. The first start after the update converts each verifier once, about 10 s each. The wake decision does not change. Measured on one MK1 satellite (bench): about 70 MB less private memory in each listening process (124 MB before, 54 MB after). (#129)
- **When memory runs out, the satellite stops the upload or the listening beam before the voice.** The voice program has a low kernel memory score, the listening worker and the voice learning a higher one, and the upload of the recordings the highest. The upload no longer has a 150 MB limit, which had no effect. The listening worker, the second listening process, also runs with a lower processor priority. (#130)
- **A factory reset deletes the verifiers of all words.** Before, it left the verifiers of the extra words on the card. The reset now deletes every `*_verificador.pkl` in the models folder, their backup copies (`.anterior`, `.bak.*`) and temporary copies, and the copies that load them. (#129)
- **The satellite uses less processor time for its network checks.** A quick check runs each minute: one `nmcli`, one route read and one ping. The full check (three pings and the recovery) runs only when the network is not at rest. The network sensors in Home Assistant are read again only when they can have changed, and at least every 5 minutes. The outcome for the owner does not change, except that a change that shows in neither the route table nor the local addresses can reach Home Assistant up to 5 minutes late. (#131)
- **A new verifier reaches the listening beam at once.** A second voice learning, or a verifier from the server, changes the verifier file and no setting. The second listening process now gets it too. Before, it kept the old verifier until it started again. (#131)

## Changes by area

- **Satellite program:** the wake word threshold changes only when the room data clearly point one way. (#123)
- **Server agent:** the nightly wake word measure says how firmly the data support the threshold that it proposes. (#123)
- **Satellite program:** the wake word models run in LiteRT. (#127)
- **Satellite program:** gain and level of the audio in numpy. (#128)
- **Satellite program and agent:** the wake word verifier runs without scikit-learn, and the factory reset deletes the verifier of every word. (#129)
- **Satellite units:** memory priority of the voice, the agent and the upload. (#130)
- **Satellite program and agent:** cheap network checks. (#131)

## Known limits

- The certainty rule of the wake word threshold was tested with invented room data. No morning in the house ran it yet. (#123)
- A real lack of memory was not provoked on a satellite. The kernel order is set, but was not tested on a Pi.
- The MK2 has two listening processes. It was not measured with this change.
- On a satellite with a listening beam, the first start after the update can pause the beam for 10 minutes, once. The second process also waits for the conversions of the verifiers, with a limit of 60 s. The voice works in that time.
- After a rollback to a release before this one, a factory reset does not delete the converted verifier files (`.verifier-*.npz`). The older agent does not know them.

## Promotion gate

- [ ] **The wake word threshold holds.** Read the morning of an alpha satellite after the first night with the new server. Pass: the line `wake_threshold` of the VM decision log has the shares in `support`, and the Pi applies a new value only when the shares on that side of its value add up to 0.9 or more (else its journal says that the difference is inside the noise).
- [ ] **The feature models run in LiteRT.** Pass: the satellite log has `{"wake_engine": "litert"}` after each start, no line `{"wake_engine": "onnx"}` in the 48 h, no `overrun` line in the same log, and the wake word answers as before in the same rooms. A satellite with a listening beam has two listening processes: both must print `litert`. Do the 48 h run on a satellite with a listening beam too. There, apart from the first start, the log has no `listen_beam_pause` line, and both processes print `litert`.
- [ ] **A changed verifier file reaches the listening beam.** On the satellite with a listening beam, with the beam on and no open conversation, run `touch` on the verifier file of "Friday" in the models folder. The content does not change, and no person has to teach the voice again. Pass: the satellite log has two new `{"wake_engine": "litert"}` lines, one from each listening process, and no `verificador_sem_copia`, `verificador_falhou` or `listen_beam_pause` line after them, and the wake word answers as before. This does not test a complete voice learning.
- [ ] **The network check is quiet when the network is well, and it reacts when the network fails.** Pass: with a healthy network, the journal of `friday-netwatch` has no line in 10 minutes. With the router's Wi-Fi off for 3 minutes, the journal has the JSON line of the complete check, the ring turns red, and it goes back to normal by itself when the Wi-Fi returns.

## All changes

- fix(wake-word): change the threshold only when the room data clearly point one way (#123)
- feat(satellite): the feature models of the wake word run in LiteRT (#127)
- perf(satellite): gain and level of the audio in numpy (#128)
- perf(satellite): the wake word verifier runs without scikit-learn (#129)
- fix(satellite): out of memory stops the upload or the beam, not the voice (#130)
- perf(satellite): cheap network checks (#131)

**Full Changelog**: https://github.com/joseluiz98/ha-friday/compare/v0.5.2...vX.Y.Z
