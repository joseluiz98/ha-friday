<!-- DRAFT opened 24/12/2026. The version is not decided: the release owner chooses it from all merged changes
     (docs/releasing.md), renames this file to vX.Y.Z.md and replaces each X.Y.Z.
     This draft covers #115 to #120. The older PRs after v0.5.1 are not here: take the
     section "Text for the next release notes" of each one. Then write the title, the intro and the summary again.
     Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: announcements in sync, and satellites that update their own system (draft)

This release starts an announcement for the house at the same instant on all free satellites, lets the satellites update their operating system by themselves, and corrects 33 defects that a review of the code found.

- An announcement for the house is one common sound on all free satellites. Each room keeps its rules (do not disturb, volume, wake word).
- The satellites install the updates of their operating system. An alpha satellite proves them for 48 hours before a stable satellite gets them, and a satellite that does not work after an update goes back alone.
- You can cut her answer over music and make a new request, and she waits for you to finish before she gives a late answer.
- A power cut during an update or a voice learning no longer leaves a satellite stuck or with mixed files.
- The voice server moves to Debian 13 and Python 3.13, which the common sound needs.

## Behaviour changes

- **Announcements for the house play in sync.** Two or more free satellites start together. A satellite that is busy plays its own copy later, when it is free, within 5 minutes of the request. A satellite in do not disturb stays silent, as before. There is no switch for the old way. (#118)
- **The voice gateway listens on a new port, 8937.** Only the satellites of the house use it. (#118)
- **The chime of an announcement in sync comes from the gateway.** The chime setting of a satellite has no effect on it. That setting still applies when the satellite plays its own copy. (#118)
- **The server container runs on Debian 13 with Python 3.13.** She acts the same. ffmpeg, OpenSSH and Chromium are newer. This is a heavy release: the container is built again. (#115)
- **The start of a conversation on the MK2 uses the microphone channel that hears you.** Before, the start of a request said right after "Friday" was often lost. With music on the satellite, the complete conversation uses that channel. (#124)
- **The wake word on a second satellite ends the conversation left open on the first one.** From then on, the first one takes no new request, and it ends without a sound. Her speech, a tool or a request to the brain ends first. If two persons speak to two satellites at the same time, the second "Friday" ends the first conversation. (#124)
- **`Wake word tolerant to music` is now on by default on the MK2.** With music on the satellite, "Friday" with a high score opens the conversation without the voice verifier. A value that you set by hand stays. (#124)
- **On the MK1, a call with a low score that the voice verifier accepts now wakes her with music too.** The rule that it had with music stays. (#124)
- **She plays music with one tool only.** The voice no longer sees `media_player__search_media` and `media_player__play_media` when the house has the script `music_play`. Taught routines keep them. (#124)
- **"Friday" with no request keeps the protection of your first request.** A request that you open with the word or the button is never ignored as the voice of another person. (#119)
- **An answer that comes late waits for you.** If you speak when it arrives, she waits until you stop, 8 s at most. (#119)
- **A short pause restarts the 15 s limit of continuous speech.** The settings page already said so. In exchange, a TV with pauses can keep a conversation open for more time. (#119)
- **The closing volume of a routine follows what you do.** It comes at the end of the right answer. It comes at once if you cut her, and it does not come if you changed the volume by hand. (#119)
- **The result of a voice learning tells more.** It says who must teach the voice too for that word, and it gives a short reason for a failure. If a restart stops the voice learning, she tells the person to do it again. (#119)
- **A learned voice joins a new enrolment more easily.** The limit is now 0.35 or the threshold of the satellite plus 0.10, the lower of the two. (#119)
- **More notices.** You get one when a conversation cancels a calibration, when the listening direction changes slowly, and for each new failure of the voice check (one per hour at most). (#119)
- **"Forget" of a learned voice also deletes its samples.** (#119)
- **With `Automatic updates` on, the satellites now also update their operating system.** It is the same switch as for the OTA, so nobody has to press anything. (#120)
  - The first set is large, about 110 packages, and probably needs a reboot.
  - An alpha satellite installs it some hours after the release, when nobody used that satellite for 30 minutes and no reminder is near.
  - The stable satellites install it after 48 healthy hours on the alpha satellite.
  - To prevent it, turn `Automatic updates` off before the release. This also stops the OTA.
- **A satellite opens no conversation while an update installs.** This applies to the OTA too, for 45 minutes at most. Alarms and reminders still ring, but the wake word does not stop them during that time. (#120)
- **`Reboot`, `Restart` and the voice switch are refused while an update installs.** (#120)
- **The automatic reboots of a satellite wait for the end of an update.** They occur when the USB microphone stops or the network stays down. They wait 1 hour at most. (#120)
- **The automatic timers of `apt` are off on the satellites.** Only System OTA installs by itself. (#120)
- **`Update channel` applies to both kinds of update.** (#120)
- **A house with a system language other than Portuguese sees "Voice clip labels" in the sidebar, not "Rótulos de voz".** In Portuguese nothing changes. (#116)

## New features

- **One announcement, one sound in the house.** Before, each satellite started its own copy alone. Now the voice gateway sends the chime and the speech as one stream to all ready satellites. In a silent check with two real satellites (24/12), they started 1 to 8 ms apart. The check ran before the last fixes of the review. Sound with the final code is not proved yet: the Promotion gate has that test. (#118)
  - It works with `friday.announce` when the announcement is for two or more satellites. The action and its answers do not change.
  - With `device_id` for one satellite, nothing changes: that satellite plays its own copy.
  - The wake word or the button stops the announcement only in that room. The other rooms go on to the end.
  - Each satellite still gets the speech file. If the common sound does not start in 4 s, the satellite plays the file.
  - A satellite plays only for the gateway that paired with it. The pairing needs no step from a person.
  - The page [announcements.md](../how-it-works/announcements.md) tells the rules.
- **System OTA keeps the operating system of the satellites up to date.** (#120)
  - The server looks for updates every 6 hours, or when you press `Check for updates`, the button of the OTA. A set is a list of exact versions, with a number such as `2027.01.06`.
  - The proof needs 48 healthy hours on an alpha satellite, or 24 hours for a severe flaw.
  - A satellite installs at most 2 sets in 24 hours. A severe flaw does not wait for this limit.
  - Before an installation, the satellite keeps a copy of each version that it replaces.
  - After a failure, the server looks for the guilty package, holds it, and lets the other updates continue.
- **A page `System OTA` in the sidebar, for administrators, in English and Portuguese.** It shows the satellites, the sets, the history and the notices. Its buttons are `Promote`, `Stop the promotion`, `Resume` and `Go back`. (#120)
- **A `System` update entity for each satellite, and the sensor `System OTA status`.** The entity lists each changed package and marks the security ones. (#120)
- **A satellite that cannot work after an update shows a red light.** The light also comes when the satellite program does not start. Unplug the satellite and plug it in: it tries to repair itself at each start. (#120)
- **Telegram tells when an update fails.** The message names the room. An urgent one, such as a satellite that does not answer, does not wait for the morning. (#120)
- **The voice clip label page is in English and Portuguese, in the language of each person.** (#116)

## Fixes

- **An announcement that had ended could play again.** If the gateway sent the same announcement again after its end or after a cut, the satellite played it a second time. Now each satellite remembers the last 20 announcements and does not repeat them. A code review found this on 24/12. Nobody reported it in the house. (#118)
- **A request said right after "Friday" lost its start on the MK2.** The conversation channel is silent while the board moves its beams, up to 1.2 s after the word. Measured on 433 wake words: 9.8% of the speech in that time was lost, 21% with a beam lock and 32% with music. The other channel lost 0.1%. (#124)
- **"Friday" was refused with music on the MK2.** The voice verifier gives a low score to a real call with music. In 2.4 h of recorded sound with music, the new rule wakes her for 7 more calls and loses none. (#124)
- **She said "done" over a wrong song.** The play tool of Home Assistant answers "success" for any song. The script `music_play` tells what plays. (#124)
- **Two satellites could stay in conversation with the same person.** The one left behind answered the room, and sometimes did the request again. (#124)
- **A cut of her answer over music closed the conversation.** Now the conversation stays open for the new request. A cut in a pause no longer leaves it without a time limit. (#119)
- **Sound from before the end of a conversation could close the next one after 4 s.** (#119)
- **A gap of 1.5 s in a reminder ended it.** (#119)
- **She could use an old noise level** after a second beam lock in 30 s and after a mute. (#119)
- **Music could stay stopped when "Music ducking" was turned off while the music was low.** Now it comes back at once. (#119)
- **A new voice learning cleared what she had learned about the other persons.** Now it starts again only for the person who recorded. (#119)
- **A failure to save a voice learning left mixed files.** Now every file goes back, also after a power cut during the save. (#119)
- **Two notices of the same type became one, with the data of the last.** Now one message says both. (#119)
- **Two satellites could answer the same request** when one of them had already started alone. (#119)
- **A power cut during an update left a satellite stuck.** Now it goes back to the last good version and can update again. A failed update also puts back all the system files. (#117)

## Changes by area

- **Satellite program:**
  - A second Sendspin player, only for announcements, starts with the program. The music player does not change. (#118)
  - Corrections in the cut of an answer, the reminders, the noise level, the calibration and the voice learning. (#119)
  - No wake word is scored while the update light is on, and the error light has a second cause. (#120)
  - It selects the microphone channel of the conversation for each frame, and writes the journal line `conversation_channel`. The wake word rule with music has two ways to pass. (#124)
- **Satellite agent:**
  - The update helper finishes a way back that a power cut stopped, and comes back only from a complete safety copy. (#117)
  - It downloads a set of System OTA, waits for a safe moment, installs it and reports the health. The OTA and System OTA never install at the same time. (#120)
  - After a release that went back, the next release brings all its system files. (#120)
- **Voice gateway (VM):**
  - A new announcement server sends one stream to all ready satellites. (#118)
  - The gateway runs on Python 3.13. (#115)
  - Corrections in the first request, the late answers, the closing volume and the choice of satellite. (#119)
  - It ends the conversation left open on another satellite, and declares one tool to play music. (#124)
- **Server agent:**
  - A change of the vault file list now installs the gateway again in an update. (#118)
  - Corrections in the learned voices and in the notices. A manual install request no longer holds an old package. (#119)
  - It closes the sets of System OTA, follows the proof, looks for the guilty package and sends the notices. (#120)
- **Integration:** the page, the `System` entity and the sensor of System OTA (#120), and the label page in two languages (#116).
- **Image:** the server image moves to Debian 13, and it gets the library of the announcement server (five new packages, 8 MiB). (#115, #118) The check of the satellite image looks for the announcement player. (#118) The package list of the satellite image comes from the inventory, and a new image has System OTA from the first boot. (#120)
- **Packaging:** the satellite package carries the announcement player. (#118) The daily backup also keeps the state and the history of System OTA. (#120)
- **Repository tooling:**
  - A silent check of announcements on the real satellites, and a new page, `announcements.md`. (#118)
  - The gateway tests can run on an image that is not in production yet. (#115)
  - Each PR writes its notes in `next.md`, and the last PR of a release gives the number. (#119)
  - An inventory of all third-party software, and a check in CI that finds a new item that is not in it. (#120)
- **Migrations:** `0011_system_ota` installs the update helper and the red light, and turns the timers of `apt` off. (#120)

## Known limits

- A satellite that was busy plays alone later, not in step with the others.
- After a cut, a satellite takes no part in the common sound for 5 s. After its own copy, for about 1 s.
- For 3 to 7 s after a restart of the gateway, each satellite plays its own copy.
- A message for one room can pass ahead of a house announcement that waits.
- A very long new text can make a slow satellite start alone.
- The music can go down up to 2 s before the chime, when another satellite answers slowly.
- After a wake word, up to 0.3 s of the announcement can still play while the house selects the satellite.
- After a change of the gateway address, restart the satellite program.
- A cough before the request still uses the protection of the first request.
- When she drops 6 s of TV sound, a sentence that starts in the last seconds loses its start.
- Two satellites can still both answer in a rare order of events.
- With the continuous sound cutoff at 0, sound with no pause keeps a conversation open.
- A learned voice that you delete can be learned again from new conversations.
- A power cut in the last instant of the save of a voice learning can leave the new threshold with the previous files. The first verifier of a word also stays.
- The update helper that is installed today does this update. The full protection against a power cut starts with the update after it.
- **System OTA:** no real satellite installed a set before this release. The times on a Pi 3 are unknown.
- The kernel, the firmware, Python libraries, the music player and the server are not covered yet.
- The first preparation can take from 20 to 60 minutes (an estimate). She hears during it, but the page shows no progress.
- A fault that only needed a restart makes a set guilty. The search then looks for a package that does not exist.
- A package that one satellite cannot copy is held for all satellites, and tried again after 7 days.
- A satellite with no network for 15 minutes during an installation makes the set count as failed, and Telegram sends an urgent message.
- While the card is completely full, no red light comes.
- After a server that goes back to an older release, the satellites keep the light of a waiting update until the server is new again.
- On a satellite that goes back to v0.5.1, the timers of `apt` stay off.
- An old failed set that is not one of the 10 newest cannot be promoted on the page.
- A file capability that a person set by hand is lost by a way back.
- After a way back over a new `ca-certificates`, two old root certificates stay off. The version of the package is the old one.
- One time a day, the satellite reads its package list for about 1 second. A phrase in that second can miss its voice score.

- **Microphone channel:** how the voice model hears a complete conversation on the channel used with music is not measured. The voice check accepts as many wake words on both channels, but a TV voice on the new channel is not measured.
- A satellite that you left for another one shows its listening light for 2 s or more, and does not take requests in that time.
- The nightly measure of the wake word threshold does not count false wakes that skip the voice verifier with music.
- Two persons who talk to two satellites at the same time: the second "Friday" ends the conversation of the first person.
- The new rule of the wake word with music was proved on 2.4 h of recorded sound. That is not enough to know the rate of false wakes.

## House side

- tool media_player__search_media: no taught routine uses it. (#124)
- tool media_player__play_media: no taught routine uses it. (#124)
- The script `music_play` of the house answers `artist_matches` since 26/12. It is a house package, not in this release. (#124)

Both satellites were read on 24/12: update state `installed`, none stuck. (#117)

## Promotion gate (stable)

- [ ] **Before the pre-release: a way back.** `binary_sensor.friday_server_snapshot_ready` is on, and the last `vzdump` of the VM on the Proxmox host is less than 26 h old.
- [ ] **The new server base works.** Ask each satellite for the time and turn a light on and off. Ask the brain by voice for something that needs a web page. Ask it on Telegram for data that it reads by SSH, and send it a voice note with a request for a voice answer. Each one gets its answer, and the container log has no traceback. One hour after the start, the bot uses at most 10 % more memory than before the update ("ram por processo" in the container log).
- [ ] **The player is installed.** Two alpha satellites have `program/bin/friday-announce-player` in the installed release, and their logs have no `announce_player` error.
- [ ] **In sync, at rest and over music.** Send an announcement without `device_id`. There is one sound with no echo, and the gateway log has `sync` with both `satellites`. Over music, the music goes down, does not stop, and comes back to its level.
- [ ] **Each room keeps its rules.** With one satellite in a conversation, the other plays at once and the first plays after the conversation. With one in do not disturb, only the other plays, and the answer for the first is `calado`.
- [ ] **The wake word stops one room.** Say it during the speech: that room stops and listens, and the other goes on to the end.
- [ ] **The pairing survives a restart.** Restart the voice gateway, wait 10 s and send an announcement: `sync` has both `satellites`, with no action on them.
- [ ] **One satellite.** Send an announcement with `device_id`: only that satellite plays.
- [ ] **A cut over music.** Play music, ask a long question, cut her answer with "Friday" and make a new request. Pass: she answers the new request.
- [ ] **The closing volume.** Run the "bom dia" routine three times: to the end, with a cut in the middle, and with a volume change by hand. Pass: the volume changes at the end, then at once, then stays as you set it.
- [ ] **She waits.** Ask for something that she answers later, and speak when the answer is due. Pass: she waits until you stop.
- [ ] **A TV that turns on.** Turn on the TV between two conversations that start in less than 30 s. Pass: the journal line `quiet_room` of the second one has `gain_db` null.
- [ ] **One voice learning.** Pass: the Telegram message has the room in parentheses, and names a person who did not teach that word, if there is one.
- [ ] **A power cut in an update.** With this release installed on the alpha satellite, start the next update and remove the power while the state is `activating`. Pass: `/var/lib/friday/ota.json` has `rolled_back` or `failed` with the stage `interrupted`, she answers the wake word, and the update can start again.
- [ ] **System OTA: the first set.** Let the alpha satellite prepare and install it. Pass: she answers the wake word during the preparation, the `System` entity shows the set, the wake words are off for less than 45 minutes, and the times and the capture rate are written in pull request #120.
- [ ] **System OTA on an XVF3800.** Do the same there. Pass: the journal has no reboot that the update did not ask for, and `usb_recoveries` does not grow.
- [ ] **System OTA and a reminder.** Set one for about 65 minutes after the first offer. Pass: it rings in time.
- [ ] **System OTA: `Go back`.** Press it for the alpha satellite. Pass: the page shows the old set, the new set is held, and the changed configuration files and `/boot/firmware` are the same as before.
- [ ] **A power cut in a System OTA.** Unplug the satellite one time while `apt` runs. Pass: it comes back alone, the page shows that it went back, and she answers.
- [ ] **The red light.** Look at it with the program stopped, on both boards, and with the Jabra muted. Pass: the light is on, and the mute stays.
- [ ] **The look of the server.** Press `Check for updates`, with a conversation at the same time. Pass: the unit stays inside its CPU and memory limits, and no answer is late.
- [ ] **7 days** with conversation, music, timers and reminders. Pass: no restart outside a safe moment, the wake word rate stays in its normal range, and an OTA and a set that come together install one after the other.
- [ ] **The start of a request on the MK2.** Say "Friday" and a request in one breath, 10 times, 5 of them with music on that satellite. Pass: she does the 10 requests, and each `conversation_channel` line of the journal has `asr_s` of 0.9 or more, with `music` true in the 5 with music.
- [ ] **"Friday" with music on the MK2.** Say it 10 times over music on that satellite. Pass: 9 or more wake at the first try. Then let music play for 5 h in total with nobody calling. Pass: one false wake or none, in the lines `"music_relaxed": true` of `eventos_palavra.ndjson`.
- [ ] **"Friday" with music on the MK1.** Say it 10 times over music on that satellite. Pass: at least as many wake at the first try as with v0.5.1.
- [ ] **One person, one conversation.** Open a conversation on one satellite, say nothing, and call the other one. Pass: the first one goes back to idle without a sound in about 2 s, and only the second one answers. Repeat it with a question that needs the brain on the first one. Pass: its answer is spoken.
- [ ] **One tool for music.** Ask for three songs with the artist. Pass: the record of each conversation has `script__music_play` and no `media_player__play_media`, and she tells the song that plays.
- [ ] **An announcement and a System OTA.** Send a house announcement while a set installs on one satellite. Pass: the other satellite plays it, and the set installs.
- [ ] **The two pages.** Open them with the profile in Portuguese, then in English, and save one label. Pass: no text of the other language stays, and the clip leaves the list.

After promotion (stable satellites only):

- [ ] The first set on a stable satellite. Pass: the page shows no installation before 48 healthy hours of the alpha satellite.

## All changes

- build(image): voice gateway on Python 3.13 (Debian trixie) (#115)
- feat(integration): voice clip label page in English and Portuguese (#116)
- fix(ota): a satellite recovers from a power cut or a full card during an update (#117)
- feat(announcements): house announcements play in sync on all satellites (#118)
- fix: the defects that the desk checks found in the satellite, the voice gateway and the server agent (#119)
- feat: System OTA, the satellites update their operating system packages (#120)
- fix: requests lost right after the wake word and with music, two satellites in one conversation, and a wrong song told as done (#124)

**Full Changelog**: https://github.com/joseluiz98/ha-friday/compare/v0.5.1...vX.Y.Z
