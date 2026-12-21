# Satellite music identity and settings restore

## Intent
A satellite must keep its Music Assistant (MA) player, with its name, icon and volume settings, through reboots,
network changes and MA restarts. If the player is created again anyway, the integration puts the settings back.
Follows `2026-11-29-satellite-music-link` (PR #68), which left both points out of scope.

## Cause (verified 2026-12-21; MA 2.11.1, sendspin-cli 0.3.0 with sendspin-cpp 0.8.0)
- Without `id`, the player uses the MAC of the first active interface with a routable address, computed again for
  each connection. MK2 has cable and Wi-Fi.
- 07/12 21:09: MK2 connected in the same second the cable came up; a new player appeared (`up46a291bf`). The Wi-Fi MAC
  is inferred: the MA log of that day is gone. 11/12 09:22: an MA update made it connect again and a third player
  appeared (`upda90172e`), because the first one had been deleted on 08/12. The MA log shows the cable MAC on it.
- MK1 has only Wi-Fi, so it has not changed yet.
- MK1 and MK2 still have the old fixed `name = Escritório`. The image has had no `name` since v0.4.8: a new satellite
  shows up in MA with the **hostname typed in Raspberry Pi Imager**. Home Assistant (HA) names its own device
  `F.R.I.D.A.Y. <room>`, but MA keeps the hostname.
- **Regression since MA 2.11 (installed 17/12):** a Sendspin player is now "native" and MA reports its output id as the
  word `native`, not the MAC. `_matching_player_ids` compares that id with the MACs, so it finds nothing: a new
  satellite is not linked and a replaced player is not followed. Read in the MA source and consistent with the MA log;
  to be reproduced with a probe before the fix.

## Approaches
1. Fix the identity only. Prevents the known cause, but a deleted player, an empty MA or a new Pi still loses settings.
2. **Fix the identity and restore the settings (chosen by the owner, 21/12).** More code; uses the MA client inside the
   HA integration, which is not a public contract (as PR #68 already does).
3. Restore only. Rejected: duplicate players keep appearing.

Value of the fixed id: the MAC the satellite uses today, not the `sat-` id. MA already knows it, so no player is
created again, and MA still reads it as a hardware address.

## Design
### 1. Fixed identity (satellite)
- `/etc/sendspin-cli.conf` gets `id = <MAC>`.
- **New satellite:** the first boot writes the MAC of the cable interface, before the player starts. It exists on every
  Pi 3 even without a cable, so writing the card again on the same Pi gives the same player.
- **Existing satellites:** a migration writes the MAC in use now, with the same rule as the player (MK2 cable, MK1
  Wi-Fi), removes the old fixed `name`, and restarts the player. An existing `id` is kept. No player installed: nothing
  to do. No active interface: the migration fails instead of guessing.

### 2. Finding the player (integration)
Match by the MAC in the player's device identifiers; keep the output id as a second source for older MA versions.

### 3. Settings restore (integration)
- For each satellite, HA keeps a copy (its own `.storage` file, so it is in the HA backup) of: name, icon, volume
  control, mute control, minimum and maximum volume. Only values the owner changed from the default.
- The copy is taken from the linked, available player: when linked, when MA reports a settings change, and in the
  10-minute pass. **MA is the truth while the player is the same one.**
- The settings are written only when the satellite is linked to a player with a **different** MA id. Values the owner
  already set on the new player are kept. Each value is written on its own: one that MA refuses (for example a volume
  control not loaded yet) is tried again in the next pass and does not block the others.
- Until a value is restored, the copy keeps it, so a default never overwrites it. For the same reason the 10-minute
  pass only adds or changes values. A value leaves the copy only when MA reports a settings change made by a person
  (while MA starts, a volume control can look unset).
- **New Pi:** a satellite without a copy takes the copy of a satellite that is no longer in the catalog and was in the
  same room. The volume entity of the old satellite is replaced by the one of the new satellite.
- Any failure is logged and stays inside the music module.

### 4. Name of a new satellite
When it is linked and has no name set by a person, its MA name becomes `F.R.I.D.A.Y. <room>`, the same as in HA. As
decided on 29/11, names do not follow a later room change. This closes the TODO in `sendspin-cli.conf`.

### 5. Notices
The HA notice says what was restored. The "set Volume control by hand" step shows only when there is no copy: choosing
the entity needs that entity to be chosen in the settings of MA's Home Assistant provider first (not verified that the HA token may do this; it stays manual).

## Tests
- Migration and first boot: cable and Wi-Fi, Wi-Fi only, `id` present, no player, no interface, run twice.
- Link: MA 2.11 shape (`native`) and the old shape. Restore: new id, same id, owner values kept, a refused value tried
  again, defaults never saved, MA away.
- Image check: the built image has no fixed `name`, and the first boot sets `id`.

## Promotion gate (alpha)
1. After the update MK1 and MK2 keep the same players (`upcc62ee3a`, `upda90172e`): no new one.
2. MK2: reboot without the cable, then connect it and restart MA. Same player, same settings.
3. With the owner's OK, delete the MK2 player in MA: it comes back with name, icon and volume settings.

## House side (approved by the owner, 21/12)
Before the update: copy to the **active** MK2 player (`upda90172e`) the settings that exist only on the dead one
(`up46a291bf`, `media_player.friday_living_room_2`), then delete every dead satellite player from MA. Deleting it in MA
also removes it from HA.

## Non-goals
Group membership ("Todo Lugar"), EQ, selecting the entity in MA's Home Assistant provider, sendspin-cli upgrade.

## Release
Next PATCH release (v0.5.1), with release notes and a new `docs/how-it-works/` page for satellite music.
