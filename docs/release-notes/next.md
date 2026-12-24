<!-- DRAFT opened 24/12/2026. The version is not decided: the release owner chooses it from all merged changes
     (docs/releasing.md), renames this file to vX.Y.Z.md and replaces each X.Y.Z.
     This draft covers only #115 and #118 (#118 is not merged yet). The other PRs after v0.5.1 are not here: take the
     section "Text for the next release notes" of each one. Then write the title, the intro and the summary again.
     Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: announcements for the house play in sync (draft)

This release starts an announcement for the house at the same instant on all free satellites, so two rooms that hear each other no longer make an echo.

- An announcement for the house is one common sound on all free satellites.
- Do not disturb, the volume, the queue, the light and the wake word work as before in each room.
- If the common sound is not possible, each satellite plays its own copy, as it does today.
- The voice server moves to Debian 13 and Python 3.13, which the common sound needs.

## Behaviour changes

- **Announcements for the house play in sync.** Two or more free satellites start together. A satellite that is busy plays its own copy later, when it is free, within 5 minutes of the request. A satellite in do not disturb stays silent, as before. There is no switch for the old way. (#118)
- **The voice gateway listens on a new port, 8937.** Only the satellites of the house use it. (#118)
- **The chime of an announcement in sync comes from the gateway.** The chime setting of a satellite has no effect on it. That setting still applies when the satellite plays its own copy. (#118)
- **The server container runs on Debian 13 with Python 3.13.** She acts the same. ffmpeg, OpenSSH and Chromium are newer. This is a heavy release: the container is built again. (#115)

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

## Changes by area

- **Satellite program:** a second Sendspin player, only for announcements, starts with the program. The music player does not change. (#118)
- **Voice gateway (VM):**
  - A new announcement server sends one stream to all ready satellites. (#118)
  - The gateway runs on Python 3.13. (#115)
- **Server agent:** a change of the vault file list now installs the gateway again in an update. (#118)
- **Image:** the server image moves to Debian 13, and it gets the library of the announcement server (five new packages, 8 MiB). (#115, #118) The check of the satellite image looks for the announcement player. (#118)
- **Packaging:** the satellite package carries the announcement player. (#118)
- **Repository tooling:** a silent check of announcements on the real satellites, and a new page, `announcements.md`. (#118) The gateway tests can run on an image that is not in production yet. (#115)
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

## House side

None.

## Promotion gate (stable)

- [ ] **Before the pre-release: a way back.** `binary_sensor.friday_server_snapshot_ready` is on, and the last `vzdump` of the VM on the Proxmox host is less than 26 h old.
- [ ] **The new server base works.** Ask each satellite for the time and turn a light on and off. Ask the brain by voice for something that needs a web page. Ask it on Telegram for data that it reads by SSH, and send it a voice note with a request for a voice answer. Each one gets its answer, and the container log has no traceback. One hour after the start, the bot uses at most 10 % more memory than before the update ("ram por processo" in the container log).
- [ ] **The player is installed.** Two alpha satellites have `program/bin/friday-announce-player` in the installed release, and their logs have no `announce_player` error.
- [ ] **In sync, at rest and over music.** Send an announcement without `device_id`. There is one sound with no echo, and the gateway log has `sync` with both `satellites`. Over music, the music goes down, does not stop, and comes back to its level.
- [ ] **Each room keeps its rules.** With one satellite in a conversation, the other plays at once and the first plays after the conversation. With one in do not disturb, only the other plays, and the answer for the first is `calado`.
- [ ] **The wake word stops one room.** Say it during the speech: that room stops and listens, and the other goes on to the end.
- [ ] **The pairing survives a restart.** Restart the voice gateway, wait 10 s and send an announcement: `sync` has both `satellites`, with no action on them.
- [ ] **One satellite.** Send an announcement with `device_id`: only that satellite plays.

## All changes

- build(image): voice gateway on Python 3.13 (Debian trixie) (#115)
- feat(announcements): house announcements play in sync on all satellites (#118)

**Full Changelog**: https://github.com/joseluiz98/ha-friday/compare/v0.5.1...vX.Y.Z
