<!-- DRAFT opened 27/12/2026. The version is not decided: the release owner chooses it from all merged changes
     (docs/releasing.md), renames this file to vX.Y.Z.md and replaces each X.Y.Z.
     This draft covers #NNN.
     Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: public names in English (draft)

Settings, entities and announcement answers now have English names. Read the breaking changes first.

- The wake word threshold has a new setting name, and `friday.announce` answers in English. Check the automations that use them.
- Each satellite keeps its settings, also after a rollback.
- "Beam lock" and "XVF3800 delay" are now in the "Advanced" settings.
- The cost entities say "Model", because they include Claude.

## Breaking changes

- **The wake word threshold has a new setting name.** In `friday.set_setting`, `wakeword_<name>_sensitivity` is now `wakeword_<name>_threshold`. (#NNN)
  - Change each automation or script that sets the old name.
  - A satellite of an older release keeps the old name until it updates.
  - The stored value stays.
- **`friday.announce` answers in English.** (#NNN)
  - `vou_tocar` is now `playing`, `na_fila` is now `queued`, and `calado` is now `do_not_disturb`.
  - `expirado` is now `expired`, `reenviando` is now `retrying`, and `sem_suporte` is now `not_supported`.
  - `sem_satelite` is now `unknown_satellite`, and `erro` is now `error`.
  - In the answer of the action, the key `satelites` is now `satellites`.
  - Change each automation or script that reads these answers. The logbook line shows the new words too.
- **Three entities are gone.** Home Assistant removes them by itself. (#NNN)
  - The switch "Beam lock" (`beam_lock`) and the number "XVF3800 delay" (`xvf_sys_delay`) of the MK2 are now settings in "Advanced".
  - The server sensor "Memory views mode" (`memory_views_mode`) has no replacement. It showed the arm of a test that ended.
  - Remove them from your dashboards, automations and scripts.
- **The setting `volume_sons` is gone.** The program never used it. Nothing to do. (#NNN)

## Behaviour changes

- **The settings file and the local port of each satellite show English names.** They keep the old names too, so a rollback finds each value. You have nothing to do. (#NNN)
- **The cost entities of the server say "Model", not "Gemini".** The values include Claude. The entity ids stay. (#NNN)
- **The two "Alpha promotion" entities have different names:** "Alpha promotion time" and "Allow alpha promotion". The entity ids stay. (#NNN)

## New features

None.

## Fixes

None.

## Changes by area

- **Satellite program:**
  - The settings file and the local port use English names and keep the old ones. (#NNN)
  - It answers an announcement in English when the gateway asks for it. (#NNN)
- **Satellite agent:**
  - The wake word threshold has its new setting name, and the two XVF3800 settings have no entity. (#NNN)
- **Voice gateway (VM):**
  - It gives announcement answers in English, also with a satellite of an older release. (#NNN)
- **Server agent:**
  - New names for the cost and alpha promotion entities, and no memory views sensor. (#NNN)
- **Integration:**
  - It removes the three old entities, and shows the XVF3800 settings in "Advanced". (#NNN)
  - It accepts the new name of the wake word threshold, and the old name only for a satellite of an older release. (#NNN)
- **Repository tooling:** the release-number check does not count a renamed setting that keeps its old name. (#NNN)
- **Migrations:** none.

## Known limits

- Until Home Assistant restarts with the new integration, you cannot change the threshold, "Beam lock" or "XVF3800 delay" of an updated satellite. (#NNN)
- With a satellite of an older release, the entities "Beam lock" and "XVF3800 delay" stay on its device page until it updates. (#NNN)
- Until Home Assistant restarts, the three old entities stay as "unavailable". (#NNN)
- Code variables, log lines and messages between our own parts still have Portuguese names. (#NNN)

## House side

- Done: no automation, script or dashboard of the house uses the changed names (checked 27/12/2026). (#NNN)
- Done: she has no taught rule, memory or routine about them (`scripts/what_she_knows.sh`, 27/12/2026). (#NNN)

## Promotion gate (stable)

- [ ] **The settings stay after the update.** Before the update of an alpha satellite, save the answer of `GET /config` (port 8700). Update it, then say "Friday". Pass: it wakes, and `GET /config` shows the same threshold, mute, do not disturb, room and volume as before.
- [ ] **The settings stay after a rollback.** On the alpha satellite, go back to the last version. Pass: `GET /config` shows the same threshold, mute, do not disturb, room and volume.
- [ ] **Announcement answers.** With all satellites idle and do not disturb off, call `friday.announce` with no `device_id`. Pass: the answer of the action has `playing` for each satellite.
- [ ] **The old entities are gone.** Update the server and a MK2, then restart Home Assistant. Pass: the device pages have no "Beam lock", "XVF3800 delay" or "Memory views mode", and no entity of them is "unavailable". "Repairs" has no new notice. "Advanced" of the MK2 shows "Beam lock", "XVF3800 delay" and the threshold. (#NNN)

## All changes

- feat!: English names for the satellite settings, two XVF3800 entities and the announcement answers (#NNN)

**Full Changelog**: https://github.com/joseluiz98/ha-friday/compare/v0.5.3...vX.Y.Z
