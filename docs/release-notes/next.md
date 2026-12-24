# F.R.I.D.A.Y. X.Y.Z: the satellites update their own operating system

This release adds System OTA (sOTA): the satellites install the updates of their operating system by themselves, first on an alpha satellite and then on the stable ones, and go back alone when an update does harm.

- The operating system packages of the satellites are updated without a person.
- An alpha satellite proves each set of updates for 48 hours before a stable satellite gets it.
- A satellite that does not work after an update goes back to the versions it had, without network.
- A new page shows what is installed, what is in proof and what is held. You can stop, promote or go back there.
- She opens no conversation while an update installs.

## Behaviour changes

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

## New features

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

## Fixes

None.

## Changes by area

- **Satellite program:** no wake word is scored while the update light is on, and the error light has a second cause. (#120)
- **Satellite agent:**
  - It downloads a set, waits for a safe moment, installs it and reports the health. (#120)
  - The OTA and System OTA never install at the same time. (#120)
  - After a release that went back, the next release brings all its system files. (#120)
- **Server agent:** it closes the sets, follows the proof, looks for the guilty package and sends the notices. (#120)
- **Integration:** the page, the `System` entity and the sensor. (#120)
- **Image:** the package list comes from the inventory, and a new image has System OTA from the first boot. (#120)
- **Packaging:** the daily backup also keeps the state and the history of System OTA. (#120)
- **Repository tooling:** an inventory of all third-party software, and a check in CI that finds a new item that is not in it. (#120)
- **Migrations:** `0011_system_ota` installs the update helper and the red light, and turns the timers of `apt` off.

## Known limits

- No real satellite installed a set before this release. The times on a Pi 3 are unknown.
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

## House side

None. The release carries all parts.

## Promotion gate (stable)

On the alpha satellite:

- [ ] The first preparation and the first set. Pass: she answers the wake word during the preparation, the `System` entity shows the set, the wake words are off for less than 45 minutes, and the times and the capture rate are written in the pull request.
- [ ] The same on an XVF3800. Pass: the journal has no reboot that the update did not ask for, and `usb_recoveries` does not grow.
- [ ] A reminder set about 65 minutes after the first offer. Pass: it rings in time.
- [ ] `Go back`. Pass: the page shows the old set, the new set is held, and the changed configuration files and `/boot/firmware` are the same as before.
- [ ] Unplug the satellite one time while `apt` runs. Pass: it comes back alone, the page shows that it went back, and she answers.
- [ ] The red light with the program stopped, on both boards, and with the Jabra muted. Pass: the light is on, and the mute stays.
- [ ] One look of the server, with a conversation at the same time. Pass: the unit stays inside its CPU and memory limits, and no answer is late.
- [ ] 7 days with conversation, music, timers and reminders. Pass: no restart outside a safe moment, the wake word rate stays in its normal range, and an OTA and a set that come together install one after the other.

After promotion (stable satellites only):

- [ ] The first set on a stable satellite. Pass: the page shows no installation before 48 healthy hours of the alpha satellite.

## All changes

- System OTA, stage 1: operating system packages of the satellites (#120)

**Full Changelog**: https://github.com/joseluiz98/ha-friday/compare/v0.5.1...vX.Y.Z
