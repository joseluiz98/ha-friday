# System OTA (sOTA)

Status: approved by the owner (23/12/2026), with the small interface of §13 and the `Go back` button. Marks:
**[owner]** = decided by the owner. **[call]** = proposed by the designer, with the reason.

## 1. Intent

The OTA (house document `2026-11-10-friday-ota-design.md`, not in this repository) keeps **our** software current.
Nothing keeps current the software that we use and do not write: operating system, kernel, firmware, Python libraries,
music player, server container. The System OTA does this with the same safety as the OTA, and without a step by the
owner.

The owner's idea dates from 05/11/2026: updates that the satellite finds and installs by itself, as an Echo does.

### Goals

1. Security fixes and normal updates arrive without a release and without a person. **[owner]**
2. The same page in Home Assistant (HA) that installs an OTA by hand also installs a System OTA by hand. **[owner]**
3. A failure goes back by itself. The house keeps a working voice.
4. A new dependency cannot enter the project outside the System OTA. **[owner]**
5. For each version, the owner can see what changed, where, when and with which result. **[owner]**

### Non-goals

- A new Debian major version (13 to 14 on the satellites, 12 to 13 in the container). Raspberry Pi recommends a clean
  install. The System OTA only gives a notice.
- Proxmox, Home Assistant OS and add-ons.
- Firmware of the Jabra speakerphone: no known way to save it or to go back. Notice only.
- New settings. The existing channel and the existing `Automatic updates` switch control both the OTA and the System
  OTA. **[owner: same options as the OTA]**

### Anti-goals (it fails even if it works technically)

- A stable satellite gets a set before its proof in alpha. Two exceptions, shown in HA: a package that only that
  satellite has, and the first satellite of a new hardware model. No alpha can prove these.
- A satellite is out of service in the middle of its use.
- An update changes how she hears or answers, and nobody decided it.
- Updates stop, and nobody is told.
- The public repository tells which fixes a house does not have yet.

## 2. Names

| Name | Meaning |
|---|---|
| **System OTA**, short form **sOTA** | The updates of everything that is not ours. "OTA" stays the name for our software. **[owner]** |
| Set | A list of exact versions of **one part**, closed by the VM on one day. Its number is the date: `2027.01.06`. A second set on the same day is `2027.01.06.1`. |
| Target | A satellite or the server. |
| Part | What installs, is proved and goes back alone: `packages`, `python`, `boot`, `board`, `server`. |
| Proof | The healthy time of a set on an alpha satellite before stable satellites get it. |
| Held | A part or package that stays out after a failure or a test. |
| Inventory | The file in the repository that declares each third-party item. |

The number is a calendar version, not SemVer. SemVer tells the compatibility of our code. A set has no code of ours;
its useful fact is its age.

## 3. Approaches

1. **Sets closed and tested by the VM, delivered on the OTA channels (chosen).** The stable satellites get exactly what
   the alpha satellite proved. Cost: the VM keeps package files, and the satellite needs a new installer.
2. Debian's automatic updates (`unattended-upgrades`) on each satellite. Simple. Rejected: each satellite takes what
   the mirror has at that minute, so the alpha proves nothing for the others, and a bad kernel has no way back.
3. Two copies of the operating system on the card (A/B). The best way back. Rejected: all cards must be written again,
   and the official A/B tool of Raspberry Pi needs a Pi 4 or newer. The satellites are Pi 3.

For Python, the first proposal was to ship it in our releases. Rejected: it stops when no release is published.
**[owner]**

## 4. What it covers

Each item has a **mode** in the inventory:

- `auto`: the System OTA installs it.
- `button`: it installs only when the owner presses the button.
- `notice`: HA tells that a new version exists. A person decides.
- `ota`: a pull request and one of our releases bring it.

| Item | Mode | Reason |
|---|---|---|
| Satellite: Debian and Raspberry Pi packages | `auto` | |
| Satellite: Python libraries | `auto` | |
| Satellite: Sendspin player | `notice` | Changed on 24/12 **[call]**: version 0.4.0 refuses our configuration, needs a new pairing and gives the player another identity, so an automatic update stops the music. One of our releases brings it (§8.5). |
| Satellite: kernel, Pi firmware, Wi-Fi firmware | `auto` | From stage 3 (§15). |
| Satellite: XVF3800 board firmware | `button` | **[owner: include it, with a backup]** Button only: there may be no other board of this type to prove it, and it can change how she hears. |
| Satellite: Jabra firmware | `notice` | No way back. |
| Satellite: models from others (openWakeWord base models, Silero VAD) and `xvf_host.py` | `notice` | They change how she hears. |
| Server: container packages (Node base image, Chromium, ffmpeg and others) | `auto` | |
| Server: Python of the agent and of the voice gateway | `auto` | |
| Server: the two audio job images | `ota` | Changed on 24/12 **[call]**: they run for minutes, with no network, on files of the VM. Dependabot brings their versions. |
| Server: OpenClaw with its npm packages | `ota` | A new version migrates its own database. |
| Server: Pipecat, `google-genai`, `livekit-local-inference` | `ota` | Pipecat is pinned on purpose (`docs/notes/pipecat-gemini-version-branches.md`). The other two talk to the paid voice model or decide the end of a turn, and no free test covers that. **[call for the last two]** |
| Server: operating system of the VM and Docker | none | Debian updates them on the VM already. HA shows the state and a pending reboot. |

## 5. Flow

1. **Look.** Every 6 h the VM reads the package sources, PyPI and the other sources of the inventory. It checks the
   signatures of the package sources.
2. **Close a set** when something changed.
3. **Test on the VM** (§6). An item that fails is held, and the set closes without it.
4. **Alpha.** Each alpha satellite installs the set at a safe moment (§7).
5. **Proof.** 48 h healthy, or 24 h for a severe flaw.
6. **Stable.** Each stable satellite installs the newest set with a complete proof, at its own safe moment.

**A set has one part** (changed on 24/12, plan of stage 2). Before, one number had all parts of a day. With one part in
each set, the proof, the holds and the search of stage 1 work for each part without a change, and a failure of one part
cannot hold another. The numbers are shared, so a number names one set only. The daily limit is for all parts together.
When a fault starts after two parts changed, the satellite goes back from the newest one first. Until the verdict, no other set
that this satellite proves gains proof or goes to a stable one. One installation runs at a
time on a satellite, whatever its part. **[call]**

### 5.1 Cadence

- A satellite installs at most **2 sets a day**. **[owner]** The server changes at most once a day, because the change
  stops the voice of the whole house. **[call]**
- A normal Python version waits **7 days** after its publication: harmful packages on PyPI are usually found in days.
  HA shows it as waiting, with the date. No button skips the wait.
- The System OTA never chooses a version lower than the installed one. Measured on 24/12: without this rule, `pip` puts an
  older openWakeWord on the satellites, with no error, because the current one asks for a library that has no build
  for Python 3.13. Such an exception is declared in the repository, with its reason.
- A Python version that fixes a known flaw does not wait.
- **Blocked by another item:** the System OTA respects the version limits that each library declares. A fix can be
  outside the limit of an `ota` item. Example (23/12): Pipecat 1.12.0 needs `Pillow<13`, and the fixes of Pillow are in
  13.0.0. The set closes with the newest version inside the limit. HA shows "blocked by Pipecat", and Telegram tells it
  one time only. The fix then needs a new version of the `ota` item. The System OTA never forces a version against a
  declared limit.
- **Severe flaw:** it is on the public list of flaws used in attacks (CISA KEV), or it is critical, works through the
  network, and needs no password and no action by a person. It ignores the daily limit, and its proof is 24 h.
- Some Raspberry Pi packages (OpenSSL, for example) have no security label. The VM compares the versions with the
  public Debian list of flaws, and does not trust the label only.

### 5.2 Channels: the same rule as the OTA **[owner]**

- **alpha:** gets a set when the tests on the VM pass. Two alpha satellites both get it, without a wait between them.
- **stable:** gets a set only after its proof.
- **server:** follows alpha when a satellite is in alpha.
- **No satellite in alpha:** the set waits, as a pre-release does in the OTA. HA shows "waiting for proof: no satellite
  in alpha" and a `Promote system set` button. A severe flaw that waits also goes to Telegram. The owner accepted the
  price: until then, no fix is installed.
- A satellite that the VM has not seen for 7 days does not count as alpha. An old record must not look like a tester.
  **[call]**

### 5.3 Proof

- It starts when the first alpha satellite is healthy on the set. A newer set does not restart the time of an older
  one.
- Only the time with an alpha satellite on and healthy counts. A satellite that is off proves nothing. (The OTA counts
  all the time since the start.) **[call]**
- **The health is checked during all the proof**, not only after the installation. A fault that stays after a restart
  of the program, with network and server working, makes the set fail and go back. If the fault is still there after
  that, the set is not guilty and returns to the proof. **[call]**
- If a set fails while an older one is still in proof, both wait until the VM knows which one is guilty.
- **Scope of a failure.** In alpha: held for all. On a stable satellite: held for that satellite only, with a Telegram.
  Tries to find the guilty package run on alpha satellites only: each try takes a real room out of service. **[call]**
- **Server.** There is one server, so its own healthy time is its proof. With no satellite in alpha it waits for the
  button, as the others do.
- **Release and set together.** A stable satellite can have a release that is older than the release of the alpha one.
  The VM tests the set with each release in use (§6), and the health check of the satellite decides.

### 5.4 Stop and go back

- **Stop the promotion.** The OTA has a switch that stops the promotion of a version in alpha. A set in proof gets the
  same control. It is for a fault that no check sees, for example "she hears worse". **[call: the OTA has it]**
- **Go back by hand.** Each target has a `Go back` button on the page (§13). It installs the previous set again. The
  set that went back stays held for all, until a newer one exists. It is for a fault that shows only after the
  promotion. **[owner]**

## 6. Tests on the VM

Before any satellite gets a set, for each satellite and with a copy of its package status:

1. **Simulation of the installation.** It must end without a conflict. It must not remove a required package (§10).
2. **Program with the new Python.** The VM starts each of our releases in use on a satellite with the new libraries, in
   an emulated arm64 container, and runs its tests.
3. **Wake word scores.** Recordings that are already on the VM go through the old and the new libraries, with **all**
   wake words and the WakeSense files of each satellite. Limits: difference of 0.01 or less, and no decision that
   changes. A difference holds the Python part.
4. **Server image.** It builds, `pip check` passes, and the tests of the voice gateway pass inside it.

No test uses a paid model. The recordings and the scores never leave the VM.

The VM cannot prove Wi-Fi, USB audio, or the kernel on a real Pi. Only a satellite proves them.

**Limits for this work:** 1 of the 4 cores, 2 GB of memory, low priority, never together with an image build or an OTA
installation. The VM has no swap: a test without a limit could stop her. The two numbers are initial values; stage 1
measures them.

**A set opens only after a complete comparison.** A test that gives no answer with the libraries of today, or that
reaches the memory limit, says nothing: no set opens, and it runs again later. When only the new libraries give no
answer (a crash, the time limit, no score), it is their failure.

## 7. Safe moment

A satellite installs only after **30 min without use**: no conversation, music, timer, alarm, waiting message or game
stream. It also does not start:

- with a reminder or an alarm due in the next hour;
- when an OTA can install at this same moment (the OTA goes first), or while the server changes. An OTA that is stopped
  (tries finished, or held by the VM) does not block the System OTA;
- with low voltage now, or without space for the files of the way back.

The proof time of an OTA alpha does not block the System OTA: with frequent releases it would never run. **[call]**

There is no fixed hour. After 3 days without a safe moment, HA shows a notice. The button installs at once with the
rule of the OTA: never in the middle of a conversation.

During the installation the ring shows `updating`, and the satellite does not answer. The download and the preparation
run before that, with limited CPU and disk. The installation itself has no limit: a slow one is longer out of service
and has more risk of a power cut.

## 8. Parts on the satellite

Each part installs, proves its health and goes back alone. Order: `packages`, `python`, `boot`. A failed part does not undo
the parts before it.

**Health** = the health check of the OTA (program, wake words, network, agent) + the microphone delivers audio at real
time + the installed versions are the versions of the set + (parts `packages` and `boot`) the network that was there
before: every interface, and a link when there was one. Time limit for all of it: 3 min after a restart, 10 min after a
reboot. The network is no part of the health of a way back.

**Network, changed on 26/12 [call]:** the program does not say in time that the network is out, and a satellite with no
link cannot get a `Go back`. A link counts when it holds for 20 s. No link at the limit = way back, except when Wi-Fi was
the only link before and the radio hears other networks and not ours: then our router is off, and the set stays. A cable that
lost its link goes back only when there is no Wi-Fi link either.

### 8.1 `packages`

- The satellite gets the files from the VM on the OTA port, with its own token. The routes are new: update protocol v1
  does not change. The set carries a sha256 for each file.
- **Way back:** before the change, the files of the installed versions are already on the card. The satellite can go
  back without a network. The satellite makes them from the installed files (`dpkg-repack`). When this fails too, the
  package is held: nothing installs by itself without a way back. **[call]** Stage 1 must prove `dpkg-repack` on a Pi.
- Configuration files changed by us or by the owner stay.
- A set that changes a base library, `systemd` or the network programs and their libraries ends with a reboot. Other sets
  restart only our programs.
- The timers of `apt` on the satellite stop. Only the System OTA installs by itself.
- **Packages installed by hand** also get updates, from the source that the satellite has for them. A failure there
  never holds the others. HA lists them as "installed by hand".

### 8.2 `python`

Rewritten on 24/12, after a trial in an arm64 container. The first design had a folder of libraries outside the release,
links and a migration. This one needs none of them. **[call]**

- The new folder of libraries is made beside the one in use, in the folder of the release: a copy with hard links, and
  then only the libraries that change. It costs little space and time, and the current folder does not change.
- The installation exchanges the two folders in one atomic step. The way back is the same exchange. A power cut leaves the
  old folder or the new one, never none.
- A file inside the folder names its set. An OTA with the same lock file copies the folder of today, so the libraries of
  the set and that file come along.
- **An OTA with a new lock file** brings its own libraries, and the file is not there. The satellite then says that it has
  no Python set, and the VM offers the newest proved one again at the next safe moment. So a fix of the System OTA can be
  away for some hours, never for good. The first design held the release until a joined folder was ready. That stops our
  own releases when a test fails, which is worse.
- The versions in use are the floor: the VM never chooses a lower one. A release that cannot work with a newer version
  changes the mode of that library to `ota` in the inventory: the pin of the release then stays.
- The lock files of the repository stay as the base for CI. A script updates them once for each release, by pull request. It
  reads **only public sources**, never the sets of the VM: the repository must not show what a house runs.

### 8.3 `boot`

A new kernel starts **one time only** (`tryboot`). Without a health confirmation, the next start uses the old one.

- The firmware of the Pi 3 supports `tryboot`: the official documentation says all models do, and the running firmware
  shows the flag.
- The hooks of Debian copy a new kernel over the old one in the boot partition. The helper of stage 1 already turns them off
  for its own work. The new files go to their own folder, and `tryboot.txt` points to it. When a person runs `apt` by hand,
  the hooks change only the files at the top of the partition, and the satellite starts from its folder.
- The package `raspi-firmware` copies its files to the boot partition without a question, so it is `notice` until the
  rehearsal proves a way back.
- `config.txt` changes only after the health confirmation.
- When the firmware does not find the kernel in the new folder, it starts the old one with no error. So the health
  confirmation also reads the version of the kernel that runs.
- The documentation does not say if a Pi 3 can try a new `start.elf`. The rehearsal answers it. If it cannot, a new Pi
  firmware comes only with a new card. **[call]**
- During the test start, a kernel panic restarts the Pi after 10 s. The hardware watchdog covers a freeze after
  `systemd` starts.
- **Not covered:** a freeze before that needs a person to unplug the Pi. The first boot file of the Pi 3
  (`bootcode.bin`) is read before `tryboot`, so it may have no way back. It changes only when its content is different,
  with a notice before.

A rehearsal on a **spare card** proves all this before a satellite of the house gets it (§15).

### 8.4 `board` (XVF3800)

The offered version is the one that a release brings, because the maker signs nothing. **[call]** Only by the button, and
with its **own** `update` entity (`Board firmware`). The `System` button never writes the
board. The satellite refuses it with low voltage. Order: save the parameters and keep the file of the current firmware,
write the new one (same variant), check the version, the microphone and the parameters. A failure writes the old file
again. The way back was rehearsed on 17/11. If the board does not answer, its recovery mode needs a person.

### 8.5 The music player

The player is a program outside the package system, and its releases are public. The VM looks for a new release, and the
page tells it. It does not install by itself: see §4. When one of our releases brings a version 1 player, with the pairing
and the identity solved, its mode can become `auto` for versions with the same first number. The announcement player is
another copy and comes with our releases. **[call]**

## 9. Server

1. The VM builds a new image: same release, new packages and libraries. OpenClaw, Pipecat and the other `ota` items
   keep their versions.
2. It waits for 30 min without a conversation on any satellite and without work of the brain.
3. It takes the Proxmox snapshot, as the OTA does before a heavy change (owner, 10/11). As in the OTA, the change does
   not start when the snapshot is not possible, and Telegram tells it.
4. It changes the image and proves the health with the check of the OTA for the container.
5. **Failure:** it goes back to the previous image. No database migrated, so the VM does not need to go back, and the
   conversations of that time stay. The snapshot is only for the case where this fails too. The OTA uses the reverse
   order today (`server_install.py`: snapshot first), so this path is new.

**An OTA after a server set** builds the image with the lock file of the release. The VM then sees that the image has no set,
and makes the set again on top of the new release, at most one day later. Same rule as on a satellite (§8.2). **[call]**

The agent of the VM changes last, as in the OTA, with the program that replaces it today (`self_update.sh`).

**Dependabot** covers the `ota` items only. It does not read `.lock` files, so the direct pins of Pipecat and
`livekit-local-inference` move to a file that it reads. The rest belongs to the System OTA: one owner for each item.

## 10. Dependencies: the inventory

One file in the repository declares each third-party item: name, target, kind, source, mode, test, way back, and the
audio board when only one needs it. It does **not** hold the versions of a house.

Three locks keep it true **[owner: mandatory]**:

1. **One door.** The satellite image, the server image and our installers bring only what the inventory declares.
   Packages that a person installed by hand are not ours: the System OTA only updates them (§8.1).
2. **CI.** A check reads the image scripts, Dockerfiles, install scripts, migrations, lock files and the vault
   manifest. An item without a complete declaration fails the pull request. `docs/review-checklist.md` gets a line for
   it.
3. **On the satellite.** Once a day the VM compares what is installed with the inventory. HA shows a required item that
   is missing (the next set installs it) and an item that nobody declared.

Declared does not mean automatic: the mode decides. The inventory has the **direct** items only. What a direct item
brings with it has the same mode, and each set records it with its exact version. **[call]**

The first version declares what is outside the control today: Sendspin, openWakeWord base models, Silero VAD,
`xvf_host.py`.

## 11. New satellite and images

- **Image = newest stable release + newest proved set.** Its name has both numbers. The VM builds it for each stable
  release, as today, and again when its set is more than 30 days old.
- **A satellite in use never needs an image.** It is for a new card or a recovery.
- **New satellite:** pairing does not change. After the OTA of the pairing, it is a normal satellite: stable channel,
  and at its first safe moment it goes directly to the newest proved set. It does not install the sets between.
- **New hardware model:** no other satellite proved it. Its own health check decides, and HA tells that it is the first
  one.

## 12. Failures

| Case | What happens |
|---|---|
| Download fails | Nothing changed. New try with the times of the OTA. |
| A part fails its health | It goes back and is held. The other parts stay. |
| Guilty package | The VM divides the changed packages in smaller groups. Each try counts for the daily limit. After 6 tries the group stays held until a newer version exists. **[call]** |
| Power cut | The satellite writes each step before it does it. At the next start it finishes the step or goes back. |
| The way back fails | Red light (below) and Telegram. Last resort: a new card with our image. |
| The satellite does not answer 15 min after a reboot | Urgent Telegram, at any hour. |
| VM off | Nothing changes on the satellites. |
| A source is off, or a signature is wrong | No set closes from it. HA shows it after 24 h. |

**Red light.** The persistent error light that exists for "server down" gets a second cause: the satellite cannot work
after a System OTA. It goes off by itself when the health comes back. Our program draws the light, so a small
independent program draws it when ours cannot start. When the way back worked, there is **no** red light: a satellite
that works must not show an error. On the Jabra it is the alarm light, because its red light exists only for mute.
Without a kernel there is no light.

## 13. What the owner sees

| Moment | HA | Ring | Telegram |
|---|---|---|---|
| New set | `System`: installed and new version, what changes, button | update waiting | no |
| Installing | in progress | `updating` | no |
| Worked | new version, history | normal | no |
| Failed and went back | version, held part, reason | normal | yes |
| Cannot work | unavailable or error | red | yes, urgent |
| Held for 14 days, blocked by another item, new Debian, no alpha with a severe flaw | notice | normal | yes, once for each case |

### 13.1 Where it is in Home Assistant **[owner: small interface]**

Five entities, and no more:

- `System` (`update`) on each satellite and on the server, beside `Software`.
- `Board firmware` (`update`) on a satellite with the XVF3800.
- `System OTA status` (`sensor`) on the server: the worst situation of all targets.

Everything else is on one page in the sidebar, for administrators only, as the voice clip label page:

- each target: channel, installed set, proof time, held parts, `Go back`;
- the newest set: what changes (old and new version, security or normal), what waits and until when, what is held or
  blocked and why, `Promote`, `Stop the promotion`;
- history of each target: dates, parts, result;
- items that nobody declared, items installed by hand, required items that are missing.

`Go back` and `Promote` ask for a confirmation. An automation of Home Assistant cannot use what is only on the page. If
the owner needs one, that item becomes an entity.

### 13.2 Language **[owner]**

The page is born in English and Brazilian Portuguese. It uses the language of the person who looks at it, and English
for any other language. Home Assistant does not translate the sidebar title of a custom integration for each person, so
the title uses the language of the Home Assistant system. The existing label page gets the same treatment, title
included.

The look of the page goes through the `frontend-design` skill.

### 13.3 Notices and record

- Telegram uses the hours of the OTA (07:30 to 22:00) and the **room**, not the device name. Urgent messages ignore the
  hours.
- She does not speak about it.

**Record.** The VM keeps a file for each set (versions, sources, test results) and a list of events, for ever and
inside the backup. HA deletes old states, so the VM is the source. The package files stay **outside** the backup. The
VM keeps only the files of the sets that are installed, previous or in proof.

## 14. Public repository

| In the repository | Only on the VM |
|---|---|
| Code, tests, documentation | Versions installed in the house, and what is late |
| Inventory (names, sources, modes) | Sets, package files, test reports, events |
| Lock files, as today | Recordings and scores |

Reason: a list of what a house has not fixed tells where it is weak.

## 15. Delivery

Each stage is a normal release with its own promotion gate, and is useful alone. Each stage is **one pull request**, and
stage 3 is built on the branch of stage 2. The code can be ready before the proof of the stage before it: that proof
allows the **merge**, not the start of the work **[owner, 24/12]**.

1. **Packages.** Sets, tests, channels, `packages` on the satellite, HA page, notices, record, inventory with its three
   locks, red light. Python stays in the release.
2. **Python and server.** Python libraries of the satellites, score test, server image, agent and audio jobs, Dependabot.
3. **Boot, board and images** (the owner asked on 24/12 to join two stages; this pair is a **[call]**). First the rehearsal: the owner puts a
   spare card in a satellite, and it must pass a good kernel, a kernel that does not start, a kernel that starts without
   network, and a power cut in the middle. Then `boot`, then the button for the XVF3800, then the images. They are one
   stage because a new card is the only way back from a kernel that stops before Linux starts.

The first set of a satellite is the largest one, and nobody measured its time on a Pi 3. Stage 1 measures it on the
alpha satellite. If an installation takes long, grouping the sets in 2 or 3 days is a question for the owner.

Each stage updates `docs/how-it-works/` (new page `system-ota.md`), `feature-names.md` and `docs/satellite-settings.md`
when a setting changes its meaning.

## 16. Tests of the implementation

- **Set:** nothing new, two sets in one day, item held, wait of 7 days, security without wait, severe flaw, wrong
  signature, fix outside the limit of another item.
- **Channels:** alpha + stable, two alphas, no alpha with and without the button, old record in alpha, newer set during
  a proof, failure during two proofs.
- **Satellite** (false root folder, as the tests of the OTA helper): each part works, fails and goes back; power cut in
  each step; no network on the way back; file of the way back missing; OTA waiting; low voltage; reminder in the next
  hour.
- **Python with OTA:** release with a new library, release that goes back, two satellites on different releases.
- **Proof:** alpha off for part of the time, fault after 30 h, fault that stays after going back, promotion stopped.
- **Server:** image that does not build, health that fails, previous image missing, snapshot not possible, OTA after a
  System OTA (the fixes stay).
- **Inventory:** the CI check fails for a new `apt`, `pip`, `curl` or binary without a declaration.
- **Repository:** the sweep finds no version list of a house.

## 17. Known risks

- Debian does not guarantee that a package goes back to an older version. Small sets reduce the risk.
- The microphone board of the alpha satellite can differ from the board of a stable one. Then only the health check of
  the stable satellite proves its audio.
- The alpha satellite can get a new set before 48 h of the previous one. A failure can then have two suspects.
- The live gate of stage 2 must include real conversations: the free tests do not cover how she answers.

## 18. Left to the builder

- Format of the set, of the inventory and of the routes; names of the entities, files and folders.
- How to resolve the packages of a satellite on the VM. A copy of its package status and an isolated `apt`
  configuration was tried on 23/12 with real satellites, and it works.
- The libraries that need a reboot; the exact rule for "critical" in §5.1; the public sources of flaws.
- How the independent light program reaches each board.
- How the image of a set is named. Today `server_install.py` reads the installed release from the tag of the image.
- What to reuse from `ota/` in both agents. The times of §8 and §12, inside the intent above.
