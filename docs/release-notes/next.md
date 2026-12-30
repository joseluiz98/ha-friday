<!-- DRAFT opened 30/12/2026. The version is not decided: the release owner chooses it from all merged changes
     (docs/releasing.md), renames this file to vX.Y.Z.md and replaces each X.Y.Z.
     This draft covers #140.
     Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: the brain runs the long-support line of OpenClaw (draft)

This release moves the brain to OpenClaw 2026.11.35, the line that gets only corrections and security updates.

- A reminder that rings one time keeps its time when the brain restarts.
- The brain goes back to work by itself faster after a crash.
- The nightly memory work can run for more than 6 minutes.

## Behaviour changes

- **The brain has two new tools for its helpers:** `subagents` and `agents_wait`. It can look at the helpers that it started and wait for them. (#140)
- **In the first minute after the update, a search in her memory can fail.** The brain reads its database again one time. After that, the searches take the same time as before. (#140)

## New features

None.

## Fixes

- **A reminder that rings one time could lose its time.** This occurred when the brain restarted at the time of the reminder. OpenClaw corrects it. (#140)
- **The nightly memory work stopped after 6 minutes.** OpenClaw removes that limit. (#140)
- **The switch that keeps the brain warm works again with the new version.** Its patch did not find the code of OpenClaw 2026.11.10 and later. (#140)

## Changes by area

- **Server agent:** none.
- **Packaging:**
  - The server container has OpenClaw 2026.11.35, from 2026.11.6. (#140)
  - Conversations of more than 30 days stay in the database. The new version moves them to other files by default, and the backup of the essentials does not copy those files. (#140)
  - The cost collector ignores a conversation that moved to those files. (#140)
- **Migrations:** none on the satellites. The brain changes its databases one time, in about 75 s. (#140)

## Known limits

- **There is no way back for the databases without the snapshot of the VM.** (#140)
- **Tested on a copy of the brain, with no network and a false model.** Nobody tested a real answer of the model, a real Telegram message or the app on the iPhone with this version. (#140)
- The migration leaves about 70 MB of copies of the databases in the folder of OpenClaw. They hold credentials. (#140)
- Two faults of the brain were there before this release, and this release does not correct them. (#140)
  - It does not read `MEMORY.md` and `USER.md` at the start of a conversation. OpenClaw does not trust a file that another program changed.
  - A reminder that she made in a voice conversation does not ring after that conversation goes to the archive.

## House side

- **This release builds the server container again.** Before you publish it, "Snapshot available" must be on, and the last backup of the VM must be less than 26 hours old. The voice stops for about 3 minutes while the brain changes its databases. (#140)

## Promotion gate (stable)

- [ ] **The server container.** Before you publish, look at "Snapshot available" and at the last `vzdump` of the VM. After the update, look at the "Brain version" sensor and at the log of the container. Pass: the sensor is on, the backup is less than 26 hours old, the version is 2026.11.35, the log has `estado migrado para 2026.11.35`, and it does not have `coldStorage: config set failed`. (#140)
- [ ] **A real answer.** On a satellite, ask something that needs the brain, and something that is in her memory. Then send her a message on Telegram. Pass: she answers the three in the usual time. (#140)
- [ ] **Reminders.** Ask for a reminder in 5 minutes on a satellite, and another one on Telegram. Pass: the two ring at home and arrive on Telegram, and "Reminders" has the same count as before the update. (#140)
- [ ] **The night after.** Look at the log of the container and at the cost sensors in the morning. Pass: the memory work of 02:00 ends with no error, the 02:45 backup has a new file, and the cost of the brain is not zero. (#140)

## All changes

- feat(image): OpenClaw 2026.11.35, the extended-stable line (#140)

**Full Changelog**: https://github.com/joseluiz98/ha-friday/compare/v0.6.0...vX.Y.Z
