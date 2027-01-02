<!-- DRAFT opened 27/12/2026. The version is not decided: the release owner chooses it from all merged changes
     (docs/releasing.md), renames this file to vX.Y.Z.md and replaces each X.Y.Z.
     This draft covers #143 (System OTA stage 2).
     Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: the System OTA also updates the Python libraries and the server (draft)

This release lets the System OTA keep the libraries of the satellites and the software of the server up to date, with a test and a proof before each change. It is a heavy release: the server container is built again.

- The satellites now get new Python libraries, after the server tested them.
- The server updates its own base system and libraries, one change a day at most, and goes back when the change fails.
- The `System OTA` page shows each part apart, and the server has its own `System` entity with `Install`.
- After a change of system packages, a satellite that lost its network goes back by itself.
- Every version that goes into the server image is now fixed.

## Behaviour changes

- **With `Automatic updates` on, the libraries of the satellites and the software of the server change by themselves.** An alpha satellite must exist, or you press `Promote`. To stop it, turn the switch off. (#143)
- **A satellite installs at most 2 sets in 24 hours, system packages and libraries together.** A severe set does not wait. (#143)
- **A press of `Install` is for the set that was offered then.** A newer set needs a new press. (#143)
- **After a release that changes the voice container, the server waits 24 hours before a normal change.** A severe fix and `Install` do not wait. (#143)
- **A satellite checks its network after a set of system packages.** With no link, or with an interface missing, it goes back. With our router off and other Wi-Fi networks in range, the set stays. (#143)
- **An urgent message about an update reaches your phone also when the voice container is down.** Telegram needs that container, so before, "the server can be down" could not arrive. Home Assistant now sends it when Telegram cannot. The message of a release whose way back failed also stops waiting for the morning. (#143)
- **A change of the network programs now restarts the satellite (reboot).** (#143)
- **The server image takes only fixed versions.** Before, each build took the newest `pip` and `setuptools` of that moment, and `summarize` came with libraries of no fixed version. A build now also upgrades the Debian packages of the base image. She acts the same. (#143)
- **The backup of the essential files also keeps the state of the Python and server parts of the System OTA.** (#143)

## New features

- **Python libraries in the System OTA.** The server chooses the versions, with a wait of 7 days, and only a fix of a known flaw does not wait. Before a satellite gets a set, the server runs the program tests and compares the activation word scores on recordings of that satellite. (#143)
- **The server in the System OTA.** A new base image, its Debian packages, and the libraries of the voice gateway and of the server agent, built and tested on the VM. It goes in after a snapshot, with a proof of 48 hours and a `Go back`. (#143)
  - The server has a `System` update entity, with `Install`.
- **The `System OTA` page shows the parts and the server.** Each satellite shows its system packages and its Python libraries apart, each with its own state, proof and `Go back`. The page tells when the server tests new libraries, which libraries keep their version and why, and what waits for you. (#143)
- **A notice when the music player has a new version.** It is not installed by itself. (#143)

## Fixes

- **A satellite could stop at a set of system updates that the server had already deleted.** When the newest set stopped counting for one satellite (it failed there, you stopped it, or the satellite went back from it), the server chose the set before it, but the files of that set were gone. The satellite got no update and no message until a new package came out. The server now keeps the files of that set too. If the files of the newest set are lost, for example after a backup is restored, the server closes its changes again in a new set, which needs a new proof. It does not do this for a set that you stopped or went back from. `Promote` refuses a set with no files. (#143)
- **The `System` entity of a satellite could stay "in progress" after an installation ended.** Home Assistant then refused `Install` until the satellite agent started again or the offer changed. This was rare, and in the releases since v0.5.2. It happened only with an installation that the satellite had no note of: one started by hand, or one whose note a full card lost. (#143)
- **The satellites' voice library could send data to Microsoft.** onnxruntime 1.30.0, on the satellites since v0.2.0, could send a device id and usage events. The update turns this off and removes the files that it left. The server has it off too. (#143)
- **No card image was made for v0.5.2 and later.** The list of what an image must have gave a library by its old name (`libpipewire-0.3-0`; the system calls it `libpipewire-0.3-0t64`), so the last check of the image always failed. The newest image stayed at v0.5.1. The `System OTA` page also showed that library as missing. Seen on 01/01 with v0.6.0. (#143)
- **A power cut during an update of the server agent could leave it half installed.** The way back now uses a copy of the agent from before, with its libraries. It works with no internet, and it runs at the next start after a cut. (#143)

## Changes by area

- **Satellite agent:**
  - It installs and goes back from Python library sets. (#143)
  - It checks the network after a set of system packages. (#143)
- **Server agent:**
  - The System OTA has the parts for the Python libraries and for the server. (#143)
  - It keeps the files of each set that a satellite can still get. (#143)
  - An update of the agent that fails or is cut goes back by itself. (#143)
- **Integration:** the `System OTA` page shows the parts and the server, and the server has a `System` update entity. (#143)
- **Image:** the server image has only fixed versions. (#143)
- **Packaging:** the backup of the essential files takes the new state folders; `scripts/refresh_locks.py` refreshes the lock files, and Dependabot reads the fixed ones. (#143)
- **Migrations:** `0013` turns off the telemetry of the voice library on the satellites and removes its files. (#143)

## Known limits

- The network check of a satellite sees a link, not traffic: a set that breaks only addresses or names (DHCP, DNS) passes.
- With our router off and no other Wi-Fi in range, a good set goes back.
- While the server tests Python libraries, no new set of system packages closes, for hours.
- A set with a proof that hurts an alpha satellite with other hardware has no way back by itself, and sends no message.
- A change of the server can cut an answer on Telegram or a scheduled job of the brain. Only a voice conversation, and a request of the voice to the brain, hold it.
- A severe fix that is only for the server agent waits up to 48 hours while an image is in proof.
- A set with only server agent libraries has no automatic way back on a fault.
- A new dependency that refuses our Python version makes the build of a server set fail, until PyPI has one that fits.
- A power cut right after the change of the libraries on a satellite can remove the previous way back.
- An OTA with a new lock file of libraries removes the library set of a satellite until the set comes again. After any OTA, `Go back` is not offered for the libraries that are there.
- A satellite can install an older library set while a new one is tested.
- When you turn off `Automatic updates` after a new image went in, the server agent still gets its libraries.
- While a satellite prepares a set of system packages (49 minutes for the first set on the MK2), it sends no System OTA status. The proof does not count that time, and a `Go back` or a new state shows only after it.
- No real board or server proved the Python and server updates yet.

## House side

- Build the images `wakeword-trainer:1` and `friday-asr:1` again on the VM, so that they have the telemetry off. Not done.

## Promotion gate (stable)

- [ ] **Before the pre-release: a way back.** Pass: `binary_sensor.friday_server_snapshot_ready` is on, and the last `vzdump` of the VM on the Proxmox host is less than 26 h old.
- [ ] **The first Python set on an alpha satellite, and 20 calls.** Call her 20 times from the usual places on the day before, and 20 times after the set. Pass: the `System OTA` page shows the set as tested, installed and healthy, and she answers the same number of calls. Write the time out of service in the pull request.
- [ ] **An OTA after a Python set.** Pass: the page shows the same Python set again, at once or in some hours.
- [ ] **`Go back` of a Python set.** Do it on a set that came after the last OTA, else the page does not offer it. Pass: she answers, and the page shows the set as held.
- [ ] **The first server set and one `Go back`, by hand, with the owner there.** Press `Install` on the `System` entity of the server, then `Go back` on the page. Pass: after each of the two, she answers by voice and on Telegram, she opens a web page, and she remembers the last conversation from before. Write the time without voice in the pull request.
- [ ] **Ten real conversations of the house after the server set,** with music, a timer and a reminder. Pass: the owner finds no difference.
- [ ] **The satellites after the release.** Pass: an alpha satellite installs a set of system packages with no `no network link` in its journal, and has no folder `.cache/Microsoft/DeveloperTools` after a restart. A stable satellite of the previous version still shows on the page and gets its sets.
- [ ] **7 days.** Pass: no fault on the page, and no restart in a conversation. The newest `friday-essentials` file has `state/system-ota/lanes/python/state.json` and `state/system-ota/lanes/server/state.json`.

## All changes

- feat: System OTA stage 2 (#143)

**Full Changelog**: https://github.com/joseluiz98/ha-friday/compare/v0.6.1...vX.Y.Z
