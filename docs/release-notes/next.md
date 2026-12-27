<!-- DRAFT opened 26/12/2026. The version is not decided: the release owner chooses it from all merged changes
     (docs/releasing.md), renames this file to vX.Y.Z.md and replaces each X.Y.Z.
     This draft covers #123, #124, #127 to #132 and #NNN.
     Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: requests heard from the first word, and satellites that use less processor time and memory (draft)

This release makes her hear the start of a request on the MK2, wake up better with music, and keep only one conversation with each person. The satellites also use less processor time and memory to listen. Settings and announcement answers now have English names, so read the breaking changes first.

- On the MK2, a request said right after "Friday" keeps its first words, also with music. She also waits for the request when you make a short pause.
- "Friday" works better over music on both boards.
- When you call another satellite, the conversation that you left open ends. She also tells you the song that really plays.
- Setting names and announcement answers are in English. Check the automations that use them.
- The satellites listen with less processor time and memory, and the wake word threshold changes only when the room data clearly point one way.

The gain in processor time and memory was measured on one Raspberry Pi 3 (bench, 14 real clips, both installed verifiers, complete listening loop): the loop went from 65% to 42% of one
core, and the private memory of the process from 131 MB to 65 MB. The highest score of the wake word in each clip was the same. With the gain of the
listening beam, one 80 ms frame went from 54.8 ms to 34.3 ms. Not measured on a satellite with two listening processes.

## Breaking changes

- **The wake word threshold has a new setting name.** In `friday.set_setting`, `wakeword_<name>_sensitivity` is now `wakeword_<name>_threshold`. (#NNN)
  - Change each automation or script that sets the old name.
  - A satellite of an older release keeps the old name until it updates.
  - The stored value stays.
- **`friday.announce` answers in English.** (#NNN)
  - `vou_tocar` is now `playing`, `na_fila` is now `queued`, and `calado` is now `do_not_disturb`.
  - `expirado` is now `expired`, `reenviando` is now `retrying`, and `sem_suporte` is now `not_supported`.
  - `sem_satelite` is now `unknown_satellite`, and `erro` is now `error`.
  - Change each automation or script that reads these answers. The logbook line shows the new words too.
- **Three entities are gone.** Home Assistant removes them by itself. (#NNN)
  - The switch "Beam lock" (`beam_lock`) and the number "XVF3800 delay" (`xvf_sys_delay`) of the MK2 are now settings in "Advanced".
  - The server sensor "Memory views mode" (`memory_views_mode`) has no replacement. It showed the arm of a test that ended.
  - Remove them from your dashboards, automations and scripts.
- **The setting `volume_sons` is gone.** The program never used it. Nothing to do. (#NNN)

## Behaviour changes

- **The start of a conversation on the MK2 uses the microphone channel that hears you.** Before, the start of a request said right after "Friday" was often lost. With music on the satellite, the complete conversation uses that channel. (#124)
- **The wake word on a second satellite ends the conversation left open on the first one.** From then on, the first one takes no new request, and it ends without a sound. Her speech, a tool or a request to the brain ends first. If two persons speak to two satellites at the same time, the second "Friday" ends the first conversation. (#124)
- **`Wake word tolerant to music` is now on by default on the MK2.** With music on the satellite, "Friday" with a high score opens the conversation without the voice verifier. A value that you set by hand stays. (#124)
- **On the MK1, a call with a low score that the voice verifier accepts now wakes her with music too.** The rule that it had with music stays. (#124)
- **She plays music with one tool only.** The voice no longer sees `media_player__search_media` and `media_player__play_media` when the house has the script `music_play`. Taught routines keep them. (#124)
- **She changes the wake word threshold only when the room data clearly point one way.** A move that is inside the noise of the nightly measure keeps the value, with no notice. (#123)
- **The wake word runs its feature models in LiteRT on the satellites.** The decision of the wake word does not change. If LiteRT cannot load or gives other numbers, the satellite keeps the old way, and it prints one line. The gain and the level of the audio also run in numpy on the Pi, with the same bytes. (#127, #128)
- **The listening processes do not load scikit-learn.** The wake word verifier runs from a copy with its weights, read with numpy. The first start after the update converts each verifier once, about 10 s each. The wake decision does not change. Measured on one MK1 satellite (bench): about 70 MB less private memory in each listening process (124 MB before, 54 MB after). (#129)
- **When memory runs out, the satellite stops the upload or the listening beam before the voice.** The voice program has a low kernel memory score, the listening worker and the voice learning a higher one, and the upload of the recordings the highest. The upload no longer has a 150 MB limit, which had no effect. The listening worker, the second listening process, also runs with a lower processor priority. (#130)
- **A factory reset deletes the verifiers of all words.** Before, it left the verifiers of the extra words on the card. The reset now deletes every `*_verificador.pkl` in the models folder, their backup copies (`.anterior`, `.bak.*`) and temporary copies, and the copies that load them. (#129)
- **The satellite uses less processor time for its network checks.** A quick check runs each minute: one `nmcli`, one route read and one ping. The full check (three pings and the recovery) runs only when the network is not at rest. The network sensors in Home Assistant are read again only when they can have changed, and at least every 5 minutes. The outcome for the owner does not change, except that a change that shows in neither the route table nor the local addresses can reach Home Assistant up to 5 minutes late. (#131)
- **A new verifier reaches the listening beam at once.** A second voice learning, or a verifier from the server, changes the verifier file and no setting. The second listening process now gets it too. Before, it kept the old verifier until it started again. (#131)
- **The settings file and the local port of each satellite show English names.** They keep the old names too, so a rollback finds each value. You have nothing to do. (#NNN)
- **The cost entities of the server say "Model", not "Gemini".** The values include Claude. The entity ids stay. (#NNN)
- **The two "Alpha promotion" entities have different names:** "Alpha promotion time" and "Allow alpha promotion". The entity ids stay. (#NNN)

## New features

None.

## Fixes

- **A request said right after "Friday" lost its start on the MK2.** The conversation channel is silent while the board moves its beams, up to 1.2 s after the word. Measured on 433 wake words: 9.8% of the speech in that time was lost, 21% with a beam lock and 32% with music. The other channel lost 0.1%. (#124)
- **The start of a request could still be weak on the MK2 when the beam moved slowly.** The satellite now uses the other microphone channel for 1.3 s, not 1.0 s, after the conversation opens. In 11 of 212 conversations with speech at that time, the first channel was still more than 10 dB too low. (#132)
- **She answered "Friday" alone while you said the request.** The speech detector does not always take "Friday" alone as speech. Then the satellite closed the first turn at once, so the 3 s for the request did not count. This occurred in 12 of 215 conversations of the MK2 (18/12 to 26/12), and she gave no answer in 6 of them. The turn now stays open for the request. (#132)
- **"Friday" was refused with music on the MK2.** The voice verifier gives a low score to a real call with music. In 2.4 h of recorded sound with music, the new rule wakes her for 7 more calls and loses none. (#124)
- **She said "done" over a wrong song.** The play tool of Home Assistant answers "success" for any song. The script `music_play` tells what plays. (#124)
- **Two satellites could stay in conversation with the same person.** The one left behind answered the room, and sometimes did the request again. (#124)

## Changes by area

- **Satellite program:**
  - It selects the microphone channel of the conversation for each frame, and writes the journal line `conversation_channel`. (#124)
  - The wake word rule with music has two ways to pass. (#124)
  - The wake word threshold changes only when the room data clearly point one way. (#123)
  - The wake word models run in LiteRT. (#127)
  - Gain and level of the audio in numpy. (#128)
  - The wake word verifier runs without scikit-learn. (#129)
  - The settings file and the local port use English names and keep the old ones. (#NNN)
  - The first turn stays open when nobody speaks at the moment of the connection. (#132)
  - It answers an announcement in English when the gateway asks for it. (#NNN)
- **Satellite agent:**
  - The factory reset deletes the verifier of every word. (#129)
  - The wake word threshold has its new setting name, and the two XVF3800 settings have no entity. (#NNN)
- **Voice gateway (VM):**
  - It ends the conversation left open on another satellite, and declares one tool to play music. (#124)
  - It gives announcement answers in English, also with a satellite of an older release. (#NNN)
- **Server agent:**
  - The nightly wake word measure says how firmly the data support the threshold that it proposes. (#123)
  - New names for the cost and alpha promotion entities, and no memory views sensor. (#NNN)
- **Integration:**
  - It removes the three old entities, and shows the XVF3800 settings in "Advanced". (#NNN)
  - It accepts the new name of the wake word threshold, and the old name only for a satellite of an older release. (#NNN)
- **Satellite units:** memory priority of the voice, the agent and the upload. (#130)
- **Satellite program and agent:** cheap network checks. (#131)
- **Repository tooling:** the release-number check does not count a renamed setting that keeps its old name. (#NNN)
- **Migrations:** none.

## Known limits

- **Microphone channel:** how the voice model hears a complete conversation on the channel used with music is not measured. The voice check accepts as many wake words on both channels, but a TV voice on the new channel is not measured.
- A satellite that you left for another one shows its listening light for 2 s or more, and does not take requests in that time.
- The nightly measure of the wake word threshold does not count false wakes that skip the voice verifier with music.
- Two persons who talk to two satellites at the same time: the second "Friday" ends the conversation of the first person.
- The new rule of the wake word with music was proved on 2.4 h of recorded sound. That is not enough to know the rate of false wakes.
- The certainty rule of the wake word threshold was tested with invented room data. No morning in the house ran it yet. (#123)
- A real lack of memory was not provoked on a satellite. The kernel order is set, but was not tested on a Pi. (#130)
- The MK2 has two listening processes. LiteRT, the lighter verifier and the new priorities were not measured with both of them. (#127, #129, #130)
- On a satellite with a listening beam, the first start after the update can pause the beam for 10 minutes, once. The second process also waits for the conversions of the verifiers, with a limit of 60 s. The voice works in that time. (#129)
- After a rollback to a release before this one, a factory reset does not delete the converted verifier files (`.verifier-*.npz`). The older agent does not know them. (#129)
- Until Home Assistant restarts with the new integration, you cannot change the threshold, "Beam lock" or "XVF3800 delay" of an updated satellite. (#NNN)
- With a satellite of an older release, the entities "Beam lock" and "XVF3800 delay" stay on its device page until it updates. (#NNN)
- Code variables, log lines and messages between our own parts still have Portuguese names. (#NNN)

## House side

- tool media_player__search_media: no taught routine uses it. (#124)
- tool media_player__play_media: no taught routine uses it. (#124)
- Done: the script `music_play` of the house answers `artist_matches` since 26/12. It is a house package, not in this release. (#124)
- Done: no automation, script or dashboard of the house uses the changed names (checked 27/12/2026). (#NNN)
- Done: she has no taught rule, memory or routine about them (`scripts/what_she_knows.sh`, 27/12/2026). (#NNN)

## Promotion gate (stable)

- [ ] **The start of a request on the MK2.** Say "Friday" and a request in one breath, 10 times, 5 of them with music on that satellite. Pass: she does the 10 requests, and each `conversation_channel` line of the journal has `asr_s` of 0.9 or more, with `music` true in the 5 with music.
- [ ] **A pause after "Friday".** Say "Friday", wait about 1 s, and say the request. Do it 10 times on the MK2. Pass: she does the 10 requests, she never answers "Friday" alone, and the log of the voice gateway has no `id=1 source=pi_fallback` for them.
- [ ] **"Friday" with music on the MK2.** Say it 10 times over music on that satellite. Pass: 9 or more wake at the first try. Then let music play for 5 h in total with nobody calling. Pass: one false wake or none, in the lines `"music_relaxed": true` of `eventos_palavra.ndjson`.
- [ ] **One person, one conversation.** Open a conversation on one satellite, say nothing, and call the other one. Pass: the first one goes back to idle without a sound in about 2 s, and only the second one answers. Repeat it with a question that needs the brain on the first one. Pass: its answer is spoken.
- [ ] **One tool for music.** Ask for three songs with the artist. Pass: the record of each conversation has `script__music_play` and no `media_player__play_media`, and she tells the song that plays.
- [ ] **The wake word threshold holds.** Read the morning of an alpha satellite after the first night with the new server. Pass: the line `wake_threshold` of the VM decision log has the shares in `support`, and the Pi applies a new value only when the shares on that side of its value add up to 0.9 or more (else its journal says that the difference is inside the noise).
- [ ] **The feature models run in LiteRT.** Pass: the satellite log has `{"wake_engine": "litert"}` after each start, no line `{"wake_engine": "onnx"}` in the 48 h, no `overrun` line in the same log, and the wake word answers as before in the same rooms. A satellite with a listening beam has two listening processes: both must print `litert`. Do the 48 h run on a satellite with a listening beam too. There, apart from the first start, the log has no `listen_beam_pause` line, and both processes print `litert`.
- [ ] **A changed verifier file reaches the listening beam.** On the satellite with a listening beam, with the beam on and no open conversation, run `touch` on the verifier file of "Friday" in the models folder. The content does not change, and no person has to teach the voice again. Pass: the satellite log has two new `{"wake_engine": "litert"}` lines, one from each listening process, and no `verificador_sem_copia`, `verificador_falhou` or `listen_beam_pause` line after them, and the wake word answers as before. This does not test a complete voice learning.
- [ ] **The network check is quiet when the network is well, and it reacts when the network fails.** Pass: with a healthy network, the journal of `friday-netwatch` has no line in 10 minutes. With the router's Wi-Fi off for 3 minutes, the journal has the JSON line of the complete check, the ring turns red, and it goes back to normal by itself when the Wi-Fi returns.
- [ ] **The settings stay after the update.** Before the update of an alpha satellite, save the answer of `GET /config` (port 8700). Update it, then say "Friday". Pass: it wakes, and `GET /config` shows the same threshold, mute, do not disturb, room and volume as before.
- [ ] **The settings stay after a rollback.** On the alpha satellite, go back to the last version. Pass: `GET /config` shows the same threshold, mute, do not disturb, room and volume.
- [ ] **Announcement answers.** With all satellites idle and do not disturb off, call `friday.announce` with no `device_id`. Pass: the answer of the action has `playing` for each satellite.

After promotion (stable satellites only):

- [ ] **"Friday" with music on the MK1.** Before the update, say it 10 times over music on that satellite and count the wakes at the first try. Do the same after the update. Pass: the count is not lower.

## All changes

- fix(wake-word): change the threshold only when the room data clearly point one way (#123)
- fix: requests lost right after the wake word and with music, two satellites in one conversation, and a wrong song told as done (#124)
- feat(satellite): the feature models of the wake word run in LiteRT (#127)
- perf(satellite): gain and level of the audio in numpy (#128)
- perf(satellite): the wake word verifier runs without scikit-learn (#129)
- fix(satellite): out of memory stops the upload or the beam, not the voice (#130)
- perf(satellite): cheap network checks (#131)
- fix(satellite): the turn stays open for the request when nobody speaks at the connection (#132)
- feat!: English names for the satellite settings, two XVF3800 entities and the announcement answers (#NNN)

**Full Changelog**: https://github.com/joseluiz98/ha-friday/compare/v0.5.2...vX.Y.Z
