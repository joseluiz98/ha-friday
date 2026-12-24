<!-- DRAFT opened 24/12/2026. The version is not decided: the release owner chooses it from all merged changes
     (docs/releasing.md), renames this file to vX.Y.Z.md and replaces each X.Y.Z.
     This draft covers #115, #117, #118 and #119. The older PRs after v0.5.1 are not here: take the
     section "Text for the next release notes" of each one. Then write the title, the intro and the summary again.
     Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: announcements in sync, and requests that no longer get lost (draft)

This release starts an announcement for the house at the same instant on all free satellites, so two rooms that hear each other no longer make an echo. It also corrects 33 defects that a review of the code found.

- An announcement for the house is one common sound on all free satellites.
- Each room keeps its rules (do not disturb, volume, wake word). If the common sound is not possible, each satellite plays its own copy.
- You can cut her answer over music and make a new request, and she waits for you to finish before she gives a late answer.
- A power cut during an update or a voice learning no longer leaves a satellite stuck or with mixed files.
- The voice server moves to Debian 13 and Python 3.13, which the common sound needs.

## Behaviour changes

- **Announcements for the house play in sync.** Two or more free satellites start together. A satellite that is busy plays its own copy later, when it is free, within 5 minutes of the request. A satellite in do not disturb stays silent, as before. There is no switch for the old way. (#118)
- **The voice gateway listens on a new port, 8937.** Only the satellites of the house use it. (#118)
- **The chime of an announcement in sync comes from the gateway.** The chime setting of a satellite has no effect on it. That setting still applies when the satellite plays its own copy. (#118)
- **The server container runs on Debian 13 with Python 3.13.** She acts the same. ffmpeg, OpenSSH and Chromium are newer. This is a heavy release: the container is built again. (#115)
- **"Friday" with no request keeps the protection of your first request.** A request that you open with the word or the button is never ignored as the voice of another person. (#119)
- **An answer that comes late waits for you.** If you speak when it arrives, she waits until you stop, 8 s at most. (#119)
- **A short pause restarts the 15 s limit of continuous speech.** The settings page already said so. In exchange, a TV with pauses can keep a conversation open for more time. (#119)
- **The closing volume of a routine follows what you do.** It comes at the end of the right answer. It comes at once if you cut her, and it does not come if you changed the volume by hand. (#119)
- **The result of a voice learning tells more.** It says who must teach the voice too for that word, and it gives a short reason for a failure. If a restart stops the voice learning, she tells the person to do it again. (#119)
- **A learned voice joins a new enrolment more easily.** The limit is now 0.35 or the threshold of the satellite plus 0.10, the lower of the two. (#119)
- **More notices.** You get one when a conversation cancels a calibration, when the listening direction changes slowly, and for each new failure of the voice check (one per hour at most). (#119)
- **"Forget" of a learned voice also deletes its samples.** (#119)

## New features

- **One announcement, one sound in the house.** Before, each satellite started its own copy alone. Now the voice gateway sends the chime and the speech as one stream to all ready satellites. In a silent check with two real satellites (24/12), they started 1 to 8 ms apart. The check ran before the last fixes of the review. Sound with the final code is not proved yet: the Promotion gate has that test. (#118)
  - It works with `friday.announce` when the announcement is for two or more satellites. The action and its answers do not change.
  - With `device_id` for one satellite, nothing changes: that satellite plays its own copy.
  - The wake word or the button stops the announcement only in that room. The other rooms go on to the end.
  - Each satellite still gets the speech file. If the common sound does not start in 4 s, the satellite plays the file.
  - A satellite plays only for the gateway that paired with it. The pairing needs no step from a person.
  - The page [announcements.md](../how-it-works/announcements.md) tells the rules.

## Fixes

- **An announcement that had ended could play again.** If the gateway sent the same announcement again after its end or after a cut, the satellite played it a second time. Now each satellite remembers the last 20 announcements and does not repeat them. A code review found this on 24/12. Nobody reported it in the house. (#118)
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
- **Satellite agent:** the update helper finishes a way back that a power cut stopped, and comes back only from a complete safety copy. (#117)
- **Voice gateway (VM):**
  - A new announcement server sends one stream to all ready satellites. (#118)
  - The gateway runs on Python 3.13. (#115)
  - Corrections in the first request, the late answers, the closing volume and the choice of satellite. (#119)
- **Server agent:**
  - A change of the vault file list now installs the gateway again in an update. (#118)
  - Corrections in the learned voices and in the notices. A manual install request no longer holds an old package. (#119)
- **Image:** the server image moves to Debian 13, and it gets the library of the announcement server (five new packages, 8 MiB). (#115, #118) The check of the satellite image looks for the announcement player. (#118)
- **Packaging:** the satellite package carries the announcement player. (#118)
- **Repository tooling:**
  - A silent check of announcements on the real satellites, and a new page, `announcements.md`. (#118)
  - The gateway tests can run on an image that is not in production yet. (#115)
  - Each PR writes its notes in `next.md`, and the last PR of a release gives the number. (#119)
- **Migrations:** none.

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

## House side

None. Both satellites were read on 24/12: update state `installed`, none stuck. (#117)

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

## All changes

- build(image): voice gateway on Python 3.13 (Debian trixie) (#115)
- fix(ota): a satellite recovers from a power cut or a full card during an update (#117)
- feat(announcements): house announcements play in sync on all satellites (#118)
- fix: the defects that the desk checks found in the satellite, the voice gateway and the server agent (#119)

**Full Changelog**: https://github.com/joseluiz98/ha-friday/compare/v0.5.1...vX.Y.Z
