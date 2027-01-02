# System OTA (sOTA)

This page tells how the satellites and the server update the software that is not ours. It tells the parts, the sets,
the proof, the failures and what you can do.

Status: v0.6.1 (branch `feat/system-ota-python-server`). Last change: 01/01/2027.
No real board or server proved stage 2 yet.
Code: `agents/common/friday_agent_core/system_ota.py`, `agents/server/friday_server_agent/system_ota/`,
`agents/satellite/friday_satellite_agent/system_ota.py`, `agents/satellite/friday-system-apply`,
`agents/satellite/friday-system-python`,
`custom_components/friday/system_ota_panel.py`.
Spec: `docs/superpowers/specs/2026-12-23-system-ota-design.md`.
Plans: `docs/superpowers/plans/2026-12-23-system-ota-stage-1.md` and `2026-12-24-system-ota-stage-2.md`.

## Names

| Name | Meaning |
|---|---|
| System OTA, short sOTA | The automatic update of the software that we use and do not write (owner name). |
| OTA | The update of our own software. It is not part of this page. |
| Part | What has sets of its own: system packages, Python libraries, or the server. |
| Set | A list of exact versions of one part, which the VM closed on one day. |
| Alpha, stable | The two update channels of a satellite ([Update channel](../satellite-settings.md#update-channel-ota_channel)). |
| Proof | The healthy time of a set on an alpha satellite, before stable satellites get it. |
| Held | A set or a package that the System OTA does not install now. |
| Severe flaw | A flaw on the CISA list of flaws used in attacks, or one with the worst network score. |
| Way back | The files of the previous versions, kept on the card of the satellite. |
| VM | The computer of the house that runs the server of F.R.I.D.A.Y. |
| Server | The container of the voice and the brain, and the server agent that updates it. |
| Image | The files that the container starts from. |

## 1. What it updates

**Done.**

| Part | What it updates | State |
|---|---|---|
| System packages | The Debian and Raspberry Pi packages of the satellites | **Done** |
| Python libraries | The libraries of the satellite programs | **Done** |
| Server | The base image, its Debian packages, the voice gateway libraries and the server agent libraries | **Done** |
| Board and boot | Kernel and firmware, the XVF3800 board, card images with the newest proved sets | **Planned** |

- Each part has its own sets, proof, stops and way back. A failure in one part holds nothing in another part.
- A package that a person installed by hand also gets updates, from the source that the satellite has for it.
- Such a source never replaces a package that Debian or Raspberry Pi offers.
- It does not update the kernel, the Pi firmware or the Wi-Fi and Bluetooth firmware.
- It does not update the music player. The page tells when the player has a new release, and a person checks it.
- It does not move to a new Debian version. It sends one notice, because that change needs a new card.
- Only a release of ours changes the pinned libraries, OpenClaw and the other Node programs of the image.
- The satellite stops the automatic timers of `apt`. Only the System OTA installs by itself.
- Configuration files that we or the owner changed stay.

## 2. Sets

**Done.** All parts use one series of set numbers, so one number names one set.

- Every 6 hours, the VM reads the sources of the satellites. The button `Check for updates` does it now.
- The VM reads the sources of the server one time a day.
- The VM closes a set only when something changed.
- The VM keeps the files of each set that a satellite has, had, or can get now.
- It also keeps the set that a satellite gets if you stop the newer one, or if the newer one fails there.
- A satellite never gets a set with no files. If the newest set lost its files, the VM closes its changes in a new set.
  If you stopped that set or went back from it, its changes wait for something new.
- The set number is the date, for example `2027.01.06`. A second set of that day is `2027.01.06.1`.
- Before an offer, the VM simulates the installation for that satellite.
- The VM does not offer a set that cannot install, or that removes a required package.
- The first installation on a satellite can add only the tool for the way back (`dpkg-repack`). The set comes next.
  The history then says that the satellite can go back, not that it installed the set.

## 3. Python sets

**Done.** The VM chooses the versions for each satellite from the public list of Python libraries (PyPI).

- A new version waits 7 days after its publication, because harmful packages are usually found in days.
- A version that fixes a known flaw does not wait. The VM takes the lowest version that fixes it.
- A library never goes back to a lower version.
- The libraries that a release of ours pins do not move.
- A library that is not on PyPI keeps its version. The page lists each library that keeps an old version, and why.

Before a satellite gets a set, the VM tests it in emulated arm64 containers with no network:

1. It runs the program tests and the satellite agent tests of each release that a satellite has now.
   A satellite that the VM did not see for 7 days does not count.
2. It scores recordings of each satellite with the old libraries and with the new ones.
3. It compares the two scores of each activation word.

- A test that fails with the new libraries and passes with the old ones counts.
- The limit is a score difference of 0.01, and no changed decision.
- The scores use the engine that the satellite program chooses with those libraries
  ([LiteRT or onnxruntime](satellite-hardware.md)). A set that loses LiteRT fails, because the satellite then works more.
- The VM uses at most 60 recordings for each satellite. With fewer than 20, it compares no scores there.
- With no comparison, the program tests decide, and the page says which satellite had no comparison.
- The VM holds the libraries that fail. The next look closes a set without them.
- With no answer from the tests, no set opens. After a day, the page shows a source error.
- The tests can take hours. They stop for an OTA installation or an image build, and continue later.
- A test starts only with 3 GB of free memory. With less, the tests continue at a later look.

Limits:

- While the tests run, no new set of system packages closes, and `Check for updates` waits.
- A satellite can install an older set during the tests. The new set was then tested with its list from before.
- A satellite that is away when a set closes has no test of its own list.
- If the changes make more than 6 groups, the VM does not look for the bad library. One bad library then holds them all.
  The first set has about 30 libraries, so this can occur there.
- The VM image that teaches the wake words keeps its older libraries. The VM opens the WakeSense files of the satellites
  with them. Before you teach a word again, check that this image opens such a file.

On the satellite, the helper makes a second library folder and exchanges the two folders in one step.

- A Python set does not reboot the satellite. The health check and the way back of §6 apply, with no network check.
- The satellite needs free space of 5 times the download, plus 500 MB.
- An OTA with a new lock file of libraries removes the set. The set then comes again.
- Limit: after any OTA, the libraries that the satellite has have no way back. The page then offers no `Go back` for them.
- Limit: an OTA that goes back brings the libraries of before that OTA. These can be a set that you had gone back from.
- A power cut right after the exchange can remove the previous way back.

## 4. When a satellite installs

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

Measured on the MK2 (26/12, first set, 54 files): download under 1 minute, preparation 49 minutes,
installation 6 minutes. The preparation is long because the satellite packs each old version again.
She works as usual during it.

Limit: during the preparation, the satellite sends no System OTA status. The proof does not count that time.
A `Go back` or a new state shows only after it.

Limit for each day:

- A satellite installs at most 2 sets in any 24 hours (owner). The system packages and the Python libraries share it.
- A set with a severe flaw does not wait for this limit.
- A satellite installs one part at a time.

The `Install` button of the `System` entity installs now, also with automatic updates off and above the daily limit.
It never starts in the middle of a conversation.
A press is only for the set that was offered at that moment, on a satellite and on the server.
When another set takes its place before it could go in, press again.
If the first installation adds only the tool for the way back, the set comes after it without a second press.

While it installs, a satellite opens no conversation, for 45 minutes at most. This applies to the OTA too
([voice document §7](voice-turns-and-identity.md#7-no-new-conversation-during-an-update)).
During the System OTA or the OTA, the satellite also refuses `Reboot`, `Restart` and the voice switch, for 1 hour at most.

After a change of a base library, of `systemd` or of the network programs, the satellite starts again (reboot).
Other sets start only our programs again.

## 5. Proof

**Done.**

- The proof needs 48 hours of healthy time. A set with a severe flaw needs 24 hours.
- Only the time with an alpha satellite on and healthy counts.
- A newer set does not start the time of an older set again.
- An alpha satellite that the VM did not see for 7 days does not count.
- With no alpha satellite, a set waits until you press `Promote`. For a severe flaw, Telegram tells it.
- A set that changes nothing on any alpha satellite gets its time while an alpha satellite is healthy.
- If an alpha satellite has a fault for 10 minutes during the proof, it goes back by itself.
  With no way back (for example after an OTA, §3), the page shows an error and Telegram sends an urgent message.
- Time with no report for more than 5 minutes is not time of a fault. The count starts again.
- If the fault ends after the way back, the set is guilty. If the fault stays 10 minutes more, the set is free again.
- With no result of the way back in 24 hours, the set counts as guilty.
- A stable satellite checks its health only when it installs.

## 6. After a failure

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

**One part owns a fault.** A satellite gives one health state for all its parts.

- The part that already goes back owns the fault. Then a broken part, then the newest installation without a proof.
- If the fault stays after that way back, the next part is asked.
- Until the fault ends or has a verdict, the sets without a proof on that satellite get no time from any alpha.
- A part that is damaged on the server does not stop the other parts.
- After 24 hours of an unsolved fault on an alpha satellite, the page and Telegram tell it.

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
If the card is full, §9 applies. If it cannot copy one package for another reason, it installs nothing. Then:

- The VM holds that package alone, for all satellites, and closes a set without it. This is not a failure of a version.
- The VM tries the package again after 7 days.
- It tries at once when a newer version fixes a severe flaw.
- The hold also ends when that satellite has another version of the package, or when the VM does not see it for 7 days.

## 7. The server

**Done.** The server has one set at a time. A set is a new image of the release that runs, new libraries for the server
agent, or both.

**What a set can change:**

- The newest base image and the Debian packages of the image.
- The libraries of the voice gateway, except the pinned ones.
- The libraries of the server agent, except the pinned ones.

The version rules of §3 apply to the two library lists: the 7 days, the fixes and no lower version.

**Make and test.** The VM does this one time a day, at low priority, with one processor core and 2 GB of memory.

- It needs 10 GB of free disk and 3 GB of free memory.
- With less than 1 GB of free memory, the VM ends the work, and tries again 6 hours later. This is not a failure of the set.
- The page shows that as a source error.
- It waits for an OTA of the server, and a build stops when an OTA or an image build starts.
- It tests the new image with no network: the library list, the OpenClaw pin, the Python version, the gateway tests.
- It installs the new agent libraries in a test folder, and imports the whole agent.
- A set that fails is held. The same versions are not built again.
- A build with no answer is tried again. After 3 times, the versions are held.

**When it changes.** A set goes in only when all of these are true:

- A satellite is in alpha, or you pressed `Promote`.
- The `Automatic updates` switch is on, or you pressed `Install` on the server entity.
- No new image went in during the last 24 hours. A severe set does not wait for this.
- A release of ours that changes the voice container counts as a new image. Two images in one night cannot be told apart.
- No OTA installs or waits, no satellite installs, and no reminder is due in the next hour.
- For a new image: it had 30 minutes with no conversation, and Proxmox can make a snapshot of the VM.

`Install` does not wait for the 30 minutes, the switch or the 24 hours.

**The change.** The server agent makes a snapshot, starts the new image and checks its health.
If the check fails, the previous image starts again. If that also fails, the snapshot of the VM is restored.
A restored snapshot loses the conversations and recordings made after it, about 20 minutes or more.
Then the server agent changes its own libraries, and goes back to the old ones if it cannot run.
If the new libraries do not install, it tries one more time after an hour.
These libraries are part of the same set. They go in also when you turned off automatic updates after the image.

**Proof.** The server is its own tester: 48 hours of healthy time, or 24 hours for a severe set.
The time counts only when the agent has its libraries too. Healthy means that the brain answers and the voice program runs.
A fault of 10 minutes during the proof brings the previous image back by itself.
If the previous image also does not work, the set is not guilty, and the page shows it as waiting.
The second time, it waits for `Resume`.

**Way back.** `Go back` puts the previous image and agent libraries in service. Those versions are then held,
until newer ones exist. It does not wait for 30 idle minutes, but it does not start during a conversation.

**After a release of ours.** The image of the release replaces the image of the set. The VM then looks again.

Limits:

- A severe fix that is only for the server agent waits up to 48 hours while an image is in proof.
- A set with only agent libraries has no automatic way back on a fault. `Go back` works.
- A change of the server can cut an answer on Telegram or a scheduled job of the brain.
  Only a voice conversation, and a request of the voice to the brain, hold the change.

## 8. What you can do

**Done.** The page `System OTA` is in the sidebar, for administrators, in English or Portuguese. It shows each
satellite with its parts, the server, the sets, the history, the notices and what the updates do not cover.
The sensor `System OTA status` shows the worst state ([protocol](../protocol.md#system-ota)).
A library that failed the tests is in no set. The page lists it apart, under the newest sets.

Each button works on one part. The server has a `System` entity with `Install`.
For the server, the page offers `Promote` only when no satellite is alpha. It offers no `Stop` for a set in proof.

`Stop the promotion` (on a set that waits or is in proof):

- It holds that set, and each later set that has one of its packages. Severe flaws wait too.
- No stable satellite gets these sets until you press `Resume`. A satellite that has the set keeps it.
- The search for a guilty package does not try these packages until then.
- An alpha satellite can still get a later set.

`Promote` sends a set to all satellites, without the end of its proof:

- The server refuses a set that a stop holds. Press `Resume` first.
- The server refuses a set that you used `Go back` on, and a set with no files.
- It accepts a failed set only when each alpha satellite that it failed on is gone (§6).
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

## 9. When something goes wrong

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
- The set counts as failed, as in §6.
- Unplug the satellite and plug it in.

**Automatic reboots.** The satellite reboots by itself when the USB sound of the XVF3800 stops, or when the network stays
down. It does not do this during the System OTA or the OTA, because a reboot can cut the installation.
After 1 hour, these reboots can occur again, also when the installation did not end.

**Other cases.**

- The VM closes no set when less than 3 GB would stay free on its disk. The page shows it as a source error.
- A download that fails changes nothing. The satellite tries again later.
- With the VM off, no new installation starts. A satellite that installs finishes alone and reports later.
- A source that fails for 24 hours shows a notice on the page.
- A part that does not start, or that has an error, shows a notice. The other parts continue.
- A server update that fails sends a message. It is urgent when the server can be down.
- When server updates wait for 3 days, or versions are held for 14 days, Telegram tells it one time.
- A severe set for the server with no alpha satellite sends a message.
- Telegram speaks from 07:30 to 22:00, and names the room. Urgent messages do not wait.
- Telegram needs the voice container. If it cannot send an urgent message, Home Assistant sends it to your phone.
  Telegram then sends it later. The OTA does the same.

## 10. Open items

1. **Not proved on a real board or server.** No real installation of stage 2 has a result yet.
2. **A package installed by hand from another source.** If it replaced a Debian package, Debian does not take it back.
   It changes only when Debian has a newer version.
3. **Reminders.** `Install` and `Go back` do not wait for a reminder or alarm of the next hour.
4. **A fault that a restart cures.** The way back also starts the program again. Thus a fault that only needed a restart
   makes the set guilty, and the VM looks for a guilty package that does not exist.
5. **Server that goes back to an older release.** The satellites keep the `update waiting` light.
   `Install` does nothing until the server is new again.
   When it goes back to v0.6.1 or older, `lanes/` stays there with its files (gigabytes).
   A new set can then get a number that a Python or server set has.
6. **Satellite and server that both go back to v0.6.1 or older.** A Python report that was not sent can hold the later reports of
   that satellite, until 19 more reports take its place.
7. **Satellite that goes back to v0.5.1.** The timers of `apt` stay off, and no System OTA runs.
   A link of the service `friday-system-recover` stays. It does no harm.
8. **Network that fails during an installation.** A satellite with no network for 15 minutes makes the set guilty.
   This is the count of the VM. The check of the satellite (§6) does not change it.
   Telegram sends the urgent message, also when the satellite works.
9. **File capabilities.** A way back loses a file capability that a person set by hand.
10. **Root certificates.** A new `ca-certificates` can turn off old root certificates. A way back does not turn them on again.
11. **A proved set and other hardware.** A set with a proof that hurts an alpha with other hardware has no way back
    by itself, and sends no message.
