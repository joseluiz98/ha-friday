# System OTA (sOTA)

This page tells how the satellites update the software that is not ours. It tells the sets, the channels, the proof,
the failures and what you can do.

Status: v0.5.2 (branch `feat/system-ota-packages`). Last change: 27/12/2026.
No real satellite proved it yet.
Code: `agents/common/friday_agent_core/system_ota.py`, `agents/server/friday_server_agent/system_ota/`,
`agents/satellite/friday_satellite_agent/system_ota.py`, `agents/satellite/friday-system-apply`,
`custom_components/friday/system_ota_panel.py`.
Spec: `docs/superpowers/specs/2026-12-23-system-ota-design.md`.
Plan: `docs/superpowers/plans/2026-12-23-system-ota-stage-1.md`.

## Names

| Name | Meaning |
|---|---|
| System OTA, short sOTA | The automatic update of the software that we use and do not write (owner name). |
| OTA | The update of our own software. It is not part of this page. |
| Set | A list of exact package versions that the VM closed on one day. |
| Alpha, stable | The two update channels of a satellite ([Update channel](../satellite-settings.md#update-channel-ota_channel)). |
| Proof | The healthy time of a set on an alpha satellite, before stable satellites get it. |
| Held | A set or a package that the System OTA does not install now. |
| Severe flaw | A flaw on the CISA list of flaws used in attacks, or one with the worst network score. |
| Way back | The files of the previous versions, kept on the card of the satellite. |
| VM | The computer of the house that runs the server of F.R.I.D.A.Y. |

## 1. What it updates

**Done.** Stage 1 updates the Debian and Raspberry Pi packages of the satellites.

- A package that a person installed by hand also gets updates, from the source that the satellite has for it.
- Such a source never replaces a package that Debian or Raspberry Pi offers.
- It does not update the kernel, the Pi firmware or the Wi-Fi and Bluetooth firmware.
- It does not update Python libraries, the music player, board firmware or anything on the server.
- It does not move to a new Debian version. It sends one notice, because that change needs a new card.
- The satellite stops the automatic timers of `apt`. Only the System OTA installs by itself.
- Configuration files that we or the owner changed stay.

| Stage | Adds | State |
|---|---|---|
| 1 | Operating system packages of the satellites, the page, the sensor, the error light | **Done** |
| 2 | Python libraries of the satellites, the server | **Planned** |
| 3 | Kernel and firmware, the XVF3800 board, card images with the newest proved sets | **Planned** |

**Planned** (stage 2):

- A new Python version waits 7 days after its publication, because harmful packages are usually found in days.
- A Python version that fixes a known flaw does not wait.
- The server changes at most one time a day.

## 2. Sets

**Done.**

- Every 6 hours, the VM reads the package sources of the satellites. The button `Check for updates` does it now.
- The VM closes a set only when something changed.
- The VM keeps the files of each set that a satellite has, had, or can get now.
- It also keeps the set that a satellite gets if you stop the newer one, or if the newer one fails there.
- A satellite never gets a set with no files. If the newest set lost its files, the VM closes its changes in a new set.
  If you stopped that set or went back from it, its changes wait for something new.
- The set number is the date, for example `2027.01.06`. A second set of that day is `2027.01.06.1`.
- Before an offer, the VM simulates the installation for that satellite.
- The VM does not offer a set that cannot install, or that removes a required package.
- The first installation on a satellite can add only the tool for the way back (`dpkg-repack`). The set comes next.

## 3. When a satellite installs

**Done.** An alpha satellite gets a set when the VM closes it. A stable satellite gets it after the proof.
A satellite never moves to an older set by itself.

A satellite starts by itself only when all of these are true:

- The `Automatic updates` switch is on. It is the same switch as for the OTA.
- It had 30 minutes with no conversation, music, timer, alarm, waiting message or game stream.
- No reminder or alarm is due in the next hour.
- No OTA can install now, and the server does not change.
- The satellite works well, and its voice is on.
- The voltage is good, `dpkg` is free and the card has space.

Before the installation, the satellite downloads the files and makes the way back. It does this at low priority, and it
still hears the wake words. If the installed packages change after that, it makes the way back again when it installs.
After this work, the satellite asks the server again before it starts. A new reminder or a stop thus counts.
If a reboot cuts this work, the satellite tries again later, with longer waits.

Limit for each day:

- A satellite installs at most 2 sets in any 24 hours (owner).
- A set with a severe flaw does not wait for this limit.

The `Install` button of the `System` entity installs now, also with automatic updates off and above the daily limit.
It never starts in the middle of a conversation.
If the first installation adds only the tool for the way back, the set comes after it without a second press.

While it installs, a satellite opens no conversation, for 45 minutes at most. This applies to the OTA too
([voice document §7](voice-turns-and-identity.md#7-no-new-conversation-during-an-update)).
During the System OTA or the OTA, the satellite also refuses `Reboot`, `Restart` and the voice switch, for 1 hour at most.

After a change of a base library, of `systemd` or of the network programs, the satellite starts again (reboot).
Other sets start only our programs again.

## 4. Proof

**Done.**

- The proof needs 48 hours of healthy time. A set with a severe flaw needs 24 hours.
- Only the time with an alpha satellite on and healthy counts.
- A newer set does not start the time of an older set again.
- An alpha satellite that the VM did not see for 7 days does not count.
- With no alpha satellite, a set waits until you press `Promote`. For a severe flaw, Telegram tells it.
- A set that changes nothing on any alpha satellite gets its time while an alpha satellite is healthy.
- If an alpha satellite has a fault for 10 minutes during the proof, it goes back by itself.
  With no way back, the page shows an error and Telegram sends an urgent message.
- Time with no report for more than 5 minutes is not time of a fault. The count starts again.
- If the fault ends after the way back, the set is guilty. If the fault stays 10 minutes more, the set is free again.
- With no result of the way back in 24 hours, the set counts as guilty.
- A stable satellite checks its health only when it installs.

## 5. After a failure

**Done.** The satellite checks its health after each installation. The limit is 3 minutes, or 10 minutes after a reboot.
If the check fails, the satellite installs the previous versions again. It needs no network for that.

The check includes the network, because nobody can reach a satellite with no link to press `Go back`.
Before a change of system packages, the satellite writes which network interfaces it has and which have a link.

| After the installation, at the time limit | Result |
|---|---|
| All interfaces are there, and one has a link that holds for 20 seconds | The set stays. |
| An interface is missing | The satellite goes back. |
| No link, and the satellite hears our Wi-Fi | The satellite goes back. |
| No link, and the satellite hears no Wi-Fi | The satellite goes back. |
| No link, only Wi-Fi had one before, and the satellite hears only other Wi-Fi networks | The set stays: our router is off. |
| No link, and before the set a cable had one | The satellite goes back. |
| No link, and before the set there was no link | The set stays. |

Limits:

- With our router off and no other Wi-Fi in range, a good set goes back.
- A Wi-Fi with a hidden name counts as a router that is off.
- A link that carries no data passes the check.

| The satellite that failed | What is held |
|---|---|
| Alpha | The set, for all. Older sets still in proof and newer sets with the same change fail too. |
| Stable | The set, for that satellite only. |

After an alpha failure, the VM looks for the guilty package:

- It divides the changed packages into groups, and tries each group on an alpha satellite that had the failure.
- It holds a group that it cannot divide.
- After 6 tries, it holds the group of that moment. The other suspects get one new try together.
- During the search, new normal updates wait. Updates for severe flaws do not wait.

A version that failed on an alpha satellite does not reach the stable satellites. Only one of these clears it:

1. That same alpha satellite is healthy with that version for 1 hour. Another satellite proves nothing for it.
2. You press `Promote`.
3. A newer version replaces it.

An alpha satellite is gone when the VM did not see it for 7 days, or when it is not alpha now.
Its failures still keep those versions from the stable satellites. It does not stop another alpha satellite in a search.

**A package with no way back.** Before an installation, the satellite makes a copy of each version that it replaces.
If the card is full, §7 applies. If it cannot copy one package for another reason, it installs nothing. Then:

- The VM holds that package alone, for all satellites, and closes a set without it. This is not a failure of a version.
- The VM tries the package again after 7 days.
- It tries at once when a newer version fixes a severe flaw.
- The hold also ends when that satellite has another version of the package, or when the VM does not see it for 7 days.

## 6. What you can do

**Done.** The page `System OTA` is in the sidebar, for administrators, in English or Portuguese. It shows each
satellite, the sets, the history, the notices and what the updates do not cover. The sensor `System OTA status` shows the
worst state ([protocol](../protocol.md#system-ota)).

`Stop the promotion` (on a set that waits or is in proof):

- It holds that set, and each later set that has one of its packages. Severe flaws wait too.
- No stable satellite gets these sets until you press `Resume`. A satellite that has the set keeps it.
- The search for a guilty package does not try these packages until then.
- An alpha satellite can still get a later set.

`Promote` sends a set to all satellites, without the end of its proof:

- The server refuses a set that a stop holds. Press `Resume` first.
- The server refuses a set that you used `Go back` on, and a set with no files.
- It accepts a failed set only when each alpha satellite that it failed on is gone (§5).
- It accepts a set that passed its proof, when a version of it failed on an alpha satellite. The page asks you first.
- It also clears the failure of the versions of that set.
- The page shows the 10 newest sets. You cannot promote an older set there.

`Go back` installs the previous set of one satellite again:

- That set is then held for all satellites, and `Promote` does not release it. A newer version brings a new set.
  Newer sets with the same versions are held too.
- It goes back one step only.
- The satellite does it when it is not in a conversation and its voice is on. It does not need the 30 minutes.
- The server refuses it while the satellite installs or is about to install.
- The server also refuses it when no previous set exists, or when a way back already waits.
- A satellite that refused your way back gets 24 hours. Then the VM drops the request, and Telegram tells it.

## 7. When something goes wrong

**Done.**

**Way back after a fault.** It waits for a reminder or alarm of the next hour, except when the program gives no answer.
The satellite can refuse to start it, for example with low voltage.
If it still refuses after 24 hours, the set is guilty. With 3 refusals or more, the page shows an error for it.

**Red light.** The satellite cannot work after an installation, and the way back also failed
([error light](satellite-error-light.md#1-causes)). Do this:

1. Unplug the satellite and plug it in. At each start, it tries to repair itself.
2. If the light stays, write a new card.

**Full card.**

- Before the first change, the satellite refuses the installation. It needs twice the size of the change, plus 500 MB.
- The satellite tries again later, with longer waits. After 3 refusals in a row, the page shows a notice.
- After the first change, the satellite deletes the downloaded files to make room, and goes on.
- If it then cannot write its result, it does not reboot on the way back. It starts only our programs again.
- A good installation can then go back, or end as failed. A later start with free space looks again.
- **Limit:** while the card stays full, no red light comes. The result `failed` is not written.

**No answer during an installation.** This applies to each installation and each way back, with or without a reboot.

- After 15 minutes with no answer, Telegram sends an urgent message.
- The time when the server was off does not count.
- The set counts as failed, as in §5.
- Unplug the satellite and plug it in.

**Automatic reboots.** The satellite reboots by itself when the USB sound of the XVF3800 stops, or when the network stays
down. It does not do this during the System OTA or the OTA, because a reboot can cut the installation.
After 1 hour, these reboots can occur again, also when the installation did not end.

**Other cases.**

- The VM closes no set when less than 3 GB would stay free on its disk. The page shows it as a source error.
- A download that fails changes nothing. The satellite tries again later.
- With the VM off, no new installation starts. A satellite that installs finishes alone and reports later.
- A source that fails for 24 hours shows a notice on the page.
- Telegram speaks from 07:30 to 22:00, and names the room. Urgent messages do not wait.

## 8. Open items

1. **Not proved on a real board.** No satellite installed a set yet. The time of an installation on a Pi 3 is unknown.
2. **A package installed by hand from another source.** If it replaced a Debian package, Debian does not take it back.
   It changes only when Debian has a newer version.
3. **Reminders.** `Install` and `Go back` do not wait for a reminder or alarm of the next hour.
4. **A fault that a restart cures.** The way back also starts the program again. Thus a fault that only needed a restart
   makes the set guilty, and the VM looks for a guilty package that does not exist.
5. **Server that goes back to an older release.** The satellites keep the `update waiting` light.
   `Install` does nothing until the server is new again.
6. **Satellite that goes back to v0.5.1.** The timers of `apt` stay off, and no System OTA runs.
   A link of the service `friday-system-recover` stays. It does no harm.
7. **Network that fails during an installation.** A satellite with no network for 15 minutes makes the set guilty.
   This is the count of the VM. The check of the satellite (§5) does not change it.
   Telegram sends the urgent message, also when the satellite works.
8. **File capabilities.** A way back loses a file capability that a person set by hand.
9. **Root certificates.** A new `ca-certificates` can turn off old root certificates. A way back does not turn them on again.
