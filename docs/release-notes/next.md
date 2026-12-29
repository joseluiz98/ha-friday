<!-- DRAFT opened 27/12/2026. The version is not decided: the release owner chooses it from all merged changes
     (docs/releasing.md), renames this file to vX.Y.Z.md and replaces each X.Y.Z.
     This draft covers #134, #135, #136 and #PRNUM.
     Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: requests heard with a fan on, and public names in English (draft)

The satellites hear a request in a noisy room, and settings, entities and announcement answers have English names. Read the breaking changes first.

- With a fan near the satellite, she misses far fewer requests. A request that arrives cut makes her ask, not act.
- When an answer takes long, she tells you that she is still working on it.
- The wake word threshold has a new setting name, and `friday.announce` answers in English. Check the automations that use them.
- The satellite with the XVF3800 does not lose its hearing when the voice program starts again.
- You can move the XVF3800 or the Jabra to the other satellite while both are on. The voices, thresholds and volume go with it.
- The sensors of hardware problems show the state now and the count of today.
- Each satellite keeps its settings, also after a rollback.
- "Beam lock" and "XVF3800 delay" are now in the "Advanced" settings, and the cost entities say "Model".

## Breaking changes

- **The wake word threshold has a new setting name.** In `friday.set_setting`, `wakeword_<name>_sensitivity` is now `wakeword_<name>_threshold`. (#134)
  - Change each automation or script that sets the old name.
  - A satellite of an older release keeps the old name until it updates.
  - The stored value stays.
- **`friday.announce` answers in English.** (#134)
  - `vou_tocar` is now `playing`, `na_fila` is now `queued`, and `calado` is now `do_not_disturb`.
  - `expirado` is now `expired`, `reenviando` is now `retrying`, and `sem_suporte` is now `not_supported`.
  - `sem_satelite` is now `unknown_satellite`, and `erro` is now `error`.
  - In the answer of the action, the key `satelites` is now `satellites`.
  - Change each automation or script that reads these answers. The logbook line shows the new words too.
- **Three entities are gone.** Home Assistant removes them by itself. (#134)
  - The switch "Beam lock" (`beam_lock`) and the number "XVF3800 delay" (`xvf_sys_delay`) of the MK2 are now settings in "Advanced".
  - The server sensor "Memory views mode" (`memory_views_mode`) has no replacement. It showed the arm of a test that ended.
  - Remove them from your dashboards, automations and scripts.
- **Two undervoltage sensors are gone.** Home Assistant removes them by itself. (#PRNUM)
  - "Undervoltage since boot" (`undervoltage_since_boot`) and "Undervoltage events" (`undervoltage_events`) are now "Undervoltage events today" (`undervoltage_events_today`).
  - Its details have the first one of today, the last one and the count since the start of the Pi.
  - Change the dashboards and automations that use the old ones.
- **The setting `volume_sons` is gone.** The program never used it. Nothing to do. (#134)

## Behaviour changes

- **She asks when a request arrives cut in the middle.** Before, she could guess the missing part and turn off the wrong device. (#135)
- **On a satellite, she says a short sentence when an answer takes more than 5 s, and another one after 30 s.** There is none with do not disturb or in a whispered conversation. (#135)
- **Music comes back during a long wait.** Before, it stayed low until the answer ended. It now goes low only when she speaks. (#135)
- **In a noisy room, the satellite filters the noise to find when you speak.** The wake word, the recordings and the assistant get the sound with no filter. (#135)
- **The settings file and the local port of each satellite show English names.** They keep the old names too, so a rollback finds each value. You have nothing to do. (#134)
- **"Throttled" is on only while the processor is slower.** Before, one short undervoltage kept it on until the next restart of the Pi. Its details tell the reason. (#PRNUM)
- **"Limited by heat" stays off when the cause is a low voltage.** Before, undervoltage turned it on too. (#PRNUM)
- **"USB recoveries" is now "USB recoveries today", and starts at zero each day.** The total is in its details. The entity id stays. (#PRNUM)
- **"Undervoltage" is now "Undervolted".** The entity id stays. (#PRNUM)
- **Each microphone has its own voices, thresholds and volume.** When you change the microphone, the satellite changes them too. Before, it kept those of the other microphone. (#PRNUM)
- **The USB watchdog restarts the Pi in fewer cases, and in one new case.** A voice program that crashes in a loop does not cause it. A capture that never starts now does, after 3 minutes. (#PRNUM)
- **The cost entities of the server say "Model", not "Gemini".** The values include Claude. The entity ids stay. (#134)
- **The two "Alpha promotion" entities have different names:** "Alpha promotion time" and "Allow alpha promotion". The entity ids stay. (#134)

## New features

- **Move a microphone while the satellites are on.** The satellite uses the voices that another satellite learned with it. It asks the server for them. (#PRNUM)
- **"Undervoltage events today"** counts the undervoltage events of the day, with the first and the last one. (#PRNUM)

## Fixes

- **She missed a complete request, or closed it in the middle.** The speech detector started with no sound before it, while you were speaking. It now starts with the 1.28 s before the conversation. In a replay of 120 requests with the noise of two fans, the missed ones went from 25 to 6. (#135)
- **She did not hear a question after a long answer in a noisy room.** The detector kept a minute of noise and her own voice in its memory. It now starts again after each answer. Both faults are in the satellites since v0.5.0. (#135)
- **With music on, an answer could get lost.** If she said "let me see" while she looked for the answer, the satellite closed the conversation. It now waits for the answer. (#135)
- **The satellite with the XVF3800 could stop hearing until the Pi restarted.** The USB driver of the Pi made the sound arrive at 1/5 of its speed. It could occur each time the voice program started again. In tests, it occurred at opening 11 and at opening 3. With the fix, it did not occur in 112. (#PRNUM)
- **The USB watchdog did not work after a swap from the Jabra to the XVF3800.** It now starts with the new board. (#PRNUM)
- **She does not say "Fale rápido" or "Fale devagar" any more.** With the speaking rate set to fast or slow, she said it before each announcement, each notice of a named timer and each sentence of a whispered reply. (#136)

## Changes by area

- **Satellite program:**
  - The settings file and the local port use English names and keep the old ones. (#134)
  - It answers an announcement in English when the gateway asks for it. (#134)
  - The speech detector starts with the sound before the conversation, and hears filtered sound in a noisy room. (#135)
  - It has one new library, the WebRTC noise suppressor. (#135)
  - Music goes back to its level while she looks for a long answer. (#135)
  - It keeps one set of voices, thresholds and volume for each microphone. (#PRNUM)
- **Satellite agent:**
  - The wake word threshold has its new setting name, and the two XVF3800 settings have no entity. (#134)
  - New sensors of hardware problems, and a corrected USB watchdog. (#PRNUM)
  - It starts again when the microphone changes, and gets the voices for it. (#PRNUM)
  - The nightly upload also sends the voices of each microphone, and says which microphone recorded them. Before, the server filed all of them as Jabra. (#PRNUM)
- **Voice gateway (VM):**
  - It gives announcement answers in English, also with a satellite of an older release. (#134)
  - It runs no action for a request that arrived cut. (#135)
  - It says the sentences while an answer takes long, only on a satellite that has this release. (#135)
  - The speaking rate goes to the speech model in the style field, not in the text. (#136)
- **Server agent:**
  - New names for the cost and alpha promotion entities, and no memory views sensor. (#134)
  - It gives a satellite the newest voices made with a microphone. (#PRNUM)
- **Integration:**
  - It removes the two old undervoltage sensors. (#PRNUM)
  - It removes the three old entities, and shows the XVF3800 settings in "Advanced". (#134)
  - It accepts the new name of the wake word threshold, and the old name only for a satellite of an older release. (#134)
- **Repository tooling:** the release-number check does not count a renamed setting that keeps its old name. (#134)
- **Migrations:** `0012_usb_audio_driver.sh` adds one USB driver option to the boot line of the Pi. The image has it too. (#PRNUM)

## Known limits

- Until Home Assistant restarts with the new integration, you cannot change the threshold, "Beam lock" or "XVF3800 delay" of an updated satellite. (#134)
- With a satellite of an older release, the entities "Beam lock" and "XVF3800 delay" stay on its device page until it updates. (#134)
- Until Home Assistant restarts, the three old entities stay as "unavailable". (#134)
- Code variables, log lines and messages between our own parts still have Portuguese names. (#134)
- The noise tests use recordings with added fan noise. Nobody measured people who speak near a real fan. (#135)
- In a noisy room, "Friday" can still be refused. The check of the voice at the wake word did not change. (#135)
- The USB driver option works only from the next restart of the Pi after the update. (#PRNUM)
- After you move a microphone, the server can need up to one hour to know the voices with it. (#PRNUM)
- The XVF3800 can still leave the USB when the power supply or the plug is bad. The release does not repair that. (#PRNUM)

## House side

- Before the update, write on each satellite which microphone made its voices. The MK1 has the voices of the Jabra, and the MK2 those of the XVF3800, but they have the other microphone since 28/12. (#PRNUM)
  - The file is `/home/jose/satelite/estado/mic_set.json`: `{"mic": "jabra", "since": 0}` on the MK1, and `{"mic": "xvf3800", "since": 0}` on the MK2.
- The system health dashboard reads the old and the new sensors since 29/12/2026. (#PRNUM)
- After the update, press "Reboot" on the satellite with the XVF3800. The MK1 already has the option (29/12/2026). (#PRNUM)
- The first volume of the taught good morning routine goes from 70% to 90%. The last volume stays at 60%. (#135)
- Done: no automation, script or dashboard of the house uses the changed names (checked 27/12/2026). (#134)
- Done: she has no taught rule, memory or routine about them (`scripts/what_she_knows.sh`, 27/12/2026). (#134)
- After the server update, delete the speech files that hold the spoken instruction, in `/srv/friday/state/announce-cache` on the VM. They are the files made with the fast rate, from 26/12/2026 22:59 to the update. The gateway makes each one again when it needs it. (#136)

## Promotion gate (stable)

- [ ] **The settings stay after the update.** Before the update of an alpha satellite, save the answer of `GET /config` (port 8700). Update it, then say "Friday". Pass: it wakes, and `GET /config` shows the same threshold, mute, do not disturb, room and volume as before.
- [ ] **The settings stay after a rollback.** On the alpha satellite, go back to the last version. Pass: `GET /config` shows the same threshold, mute, do not disturb, room and volume.
- [ ] **Announcement answers.** With all satellites idle and do not disturb off, call `friday.announce` with no `device_id`. Pass: the answer of the action has `playing` for each satellite.
- [ ] **The old entities are gone.** Update the server and a MK2, then restart Home Assistant. Pass: the device pages have no "Beam lock", "XVF3800 delay" or "Memory views mode", and no entity of them is "unavailable". "Repairs" has no new notice. "Advanced" of the MK2 shows "Beam lock", "XVF3800 delay" and the threshold. (#134)
- [ ] **No spoken instruction.** Set the speaking rate to fast. Send an announcement, and ask something in a whisper. Pass: you hear only the announcement and the answer, at a fast pace, with no "Fale rápido". (#136)
- [ ] **Requests with a fan on.** On the MK2, with a fan on, say "Friday" and a request in one breath, 10 times. Pass: she answers at least 9, and the line `quiet_room` in the log of the satellite shows `noise_filter: true`.
- [ ] **A question after an answer.** With the fan on, ask a second question without the wake word, after an answer of more than 10 s. Pass: she answers it, 5 of 5 times.
- [ ] **A quiet room is the same as before.** With the fan off, make 5 requests. Pass: she answers all, and `quiet_room` shows `noise_filter: false`.
- [ ] **The XVF3800 hears after each start.** On the satellite with the XVF3800, restart the Pi. Then press "Restart program" 10 times, one per minute, and say "Friday" after each one. Pass: she wakes 10 of 10 times, and "USB recoveries today" stays at 0. (#PRNUM)
- [ ] **The problem sensors.** Unplug and plug the power of a satellite. Pass: "Throttled" and "Undervolted" are off in normal use, and "Undervoltage events today" keeps its count after the restart. (#PRNUM)
- [ ] **A microphone moves.** With both satellites on, change the XVF3800 and the Jabra with each other. Wait 5 minutes. Pass: each satellite wakes with "Friday", its device page shows the settings of its new microphone, and the log has `"mic_set": "installed"`. (#PRNUM)
- [ ] **A long answer.** Ask something that needs a search, one time in silence and one time with music on the satellite. Pass: she says a sentence after about 5 s, and the answer comes in the same conversation. The music comes back after the sentence, and goes low before the answer.

## All changes

- feat!: English names for the satellite settings, two XVF3800 entities and the announcement answers (#134)
- fix: requests in a noisy room, cut requests and the wait for a long answer (#135)
- fix: the speaking rate is not spoken in announcements, timer notices and whispered replies (#136)
- feat: the voices follow the microphone, the capture of the XVF3800 does not become slow, and clear sensors of hardware problems (#PRNUM)

**Full Changelog**: https://github.com/joseluiz98/ha-friday/compare/v0.5.3...vX.Y.Z
