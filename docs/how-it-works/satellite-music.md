# Satellite music

This page tells how music plays on a satellite: the Music Assistant player, its fixed identity, its settings, and the audio path to the speaker.

Status: after v0.5.3 (branch `fix/model-fault-and-player-link`). Last change: 29/12/2026.
Code: `custom_components/friday/music_link.py`, `custom_components/friday/music_settings.py`, `satellite/program/firstboot.py`,
`satellite/migrations/0010_music_id.sh`, `satellite/sendspin/sendspin-cli.conf`, `satellite/audio/jabra.conf`, `satellite/audio/xvf3800.conf`,
`satellite/program/ducking.py`, `satellite/program/music_wake.py`, `voice_gateway/music_state.py`.
Specs: `docs/superpowers/specs/2026-11-29-satellite-music-link-design.md`, `docs/superpowers/specs/2026-12-21-satellite-music-identity-design.md`.
House spec: `2026-10-21-satellite-media-design.md` (not in this repository).

## Names

| Name | Meaning |
|---|---|
| Player | The Music Assistant player of one satellite. Its entity is `media_player.friday_<room>`. |
| Sendspin | The protocol and the program (`sendspin-cli`) that play the music on the satellite. |
| Client id | The name by which Sendspin shows itself to Music Assistant. Config key `id`. |
| Copy | What Home Assistant keeps of the settings of a player. It is stored by satellite. |
| Own value | A setting that a person changed. A default is not an own value. |
| Pending | A value of the copy that is not yet written to a new player. |
| Catalog | The satellite list that holds the key `player`. The voice reads it. |

## 1. The audio path

**Done.** Music Assistant sends the music to the Sendspin program on the satellite. The program plays it through ALSA.

1. Music Assistant sends 48 kHz audio. Sendspin keeps a buffer of 200 ms (`buffer-ms`).
2. Sendspin writes to the ALSA device `music_vol`. The device is a softvol named `Music`.
3. `Music` feeds the softvol `Fine`, then the shared mixer `dmix`. Voice and music share `Fine` and the board. The dmix buffer is 341 ms.
4. The satellite program lowers `Music` while she speaks. This is ducking. [satellite-settings.md](../satellite-settings.md#music-ducking-the-ducking-switch-ducking_level-and-ducking_restore-pi-keys-music_duck_percent-and-music_restore_s) holds its values.
5. The satellite volume is the `Fine` and board level. [satellite-settings.md](../satellite-settings.md#volume-the-volume-number-pi-keys-volume_pct-and-volume) holds it.

Limits:

- Voice and music share one `dmix`, so both can play at the same time.
- Announcements use a second player, not this one: [announcements.md](announcements.md).
- Music Assistant must keep the volume of the player at 100. The volume control of the player is the satellite volume number.

## 2. The identity of the player

**Done** (v0.5.1; owner decision of 21/12/2026). Each satellite has a fixed client id. It is the MAC of the cable board.

- Without a fixed id, Sendspin takes the MAC of the first active network interface each time it connects.
- The MK2 has a cable and Wi-Fi. After a reboot it connected before the cable was up. Music Assistant made a new player.
- A new satellite writes `id = <MAC of the cable board>` in `/etc/sendspin-cli.conf` at the first boot, before Sendspin starts.
  The cable board exists on every Pi 3, with or without a cable. If it does not show up, the first boot waits up to 15 s, then uses Wi-Fi.
- A satellite already in use gets the same line from migration `0010_music_id`. The id is the MAC in use at that time, so its player stays.
  The migration also removes the old fixed `name = Escritório`. A name that a person chose stays.
- The first boot and the migration keep an `id` that already exists.
- The image does not carry an `id` or a `name`. `verify_image.sh` fails the build if it does.

## 3. Finding the player

**Done.** The integration records the player of each satellite in the catalog (key `player`). The voice reads it.

- It matches the MACs that the satellite reports with the MAC of a Sendspin player in Music Assistant.
  Music Assistant 2.11 gives the MAC as a device identifier and calls the output `native`. Older versions gave the MAC as the output id. Both work.
- The rules for naming, room, exposure and retries are in [satellite-settings.md](../satellite-settings.md#volume-the-volume-number-pi-keys-volume_pct-and-volume) under "Which player is the satellite's".
- A player that a person pointed to another device (for example the TV) is never read and never written.
- The integration reads an internal part of the Music Assistant integration. If it changes, linking stops and the log has a warning. Nothing else is affected.

## 4. The settings copy and the restore

**Done** (v0.5.1; owner decision of 21/12/2026). Home Assistant keeps a copy of the own values of each player.
The copy has these keys: `name`, `icon`, `volume_control`, `mute_control`, `min_volume`, `max_volume`.

1. The copy follows the player. It updates when the satellite is linked, every 10 minutes, and when Music Assistant says a person changed the settings.
2. A pass never removes a value. While Music Assistant starts, a volume control can look unset.
   Only a change that a person makes in Music Assistant removes a value from the copy. This never removes a volume control or a mute control. Music Assistant sends the same event when it resolves a control again.
3. When the satellite gets a player with another Music Assistant id, every value of the copy becomes pending. The store is saved before any write.
4. Each pending value is written alone. A value is restored only when Music Assistant returns it.
   A value that fails stays pending and the next pass tries again, also after a restart of Home Assistant.
5. If a person already set a value on the new player, that value stays.
6. A new Pi in the room of a satellite that left the catalog takes the copy of that satellite. The volume entity changes to the one of the new satellite.
   A satellite that is still in the catalog never gives its copy away.
7. A new player that has no name gets `F.R.I.D.A.Y. <room>`. The name does not follow a later change of room.

The notice in Home Assistant lists what was restored and what is still pending.
It shows the manual step "set Volume control" only when the player has no volume control and nothing is pending.

Limits:

- The copy does not hold group membership, the equalizer or the volume level of the player.
- A volume control can be restored only if its entity is chosen in the Home Assistant provider of Music Assistant. If not, it stays pending.
- A dead player is not removed by the integration. Delete it in Music Assistant (owner, 21/12).

## 5. The voice and the wake word with music

**Done.** The voice reads the player from the catalog. It starts each conversation with the state of that player.
The read has a limit of 0.3 s. A failure gives no state, and the conversation still opens.
The voice plays, moves and stops music with Home Assistant scripts. These scripts are not in this repository.

- The script `music_play` tells the title and the artist that play. With an artist in the request, it also tells if that artist plays.
- A request with no title ("play some music") starts the personal Deezer Flow of the owner (owner, 29/12).
  Paused music goes on from where it stopped, and the queue stays. The script does this, not an instruction to the voice.
- If the house has `music_play`, the voice does not get the search tool and the play tool of Home Assistant.
  Reason: they answer "success" also when another song plays, and she then says that it is done. Taught routines can still use them.

**Done in the code.** The wake word tolerates music on all satellites. Until v0.5.2 the rule was off on the XVF3800.

- Every 3 s the satellite asks Sendspin if music plays. An answer older than 15 s counts as "not playing".
- While music plays, and for 5 s after, a wake word passes in one of two ways:
  - Its score reaches a floor. On the MK1 the floor is the threshold of the word.
    On the MK2 it is 0.5, or the threshold if that is higher.
    Then [WakeSense](feature-names.md) does not check it. The voice gate drops to 0.35 or lower.
  - It passes the rule that applies without music.
- Reason: music on the satellite lowers the WakeSense score of a real call. The wake word score stays high.
- Measured on the MK2, 15/12 to 26/12, 2.4 h of room sound with music: 24 wakes with the old rule, 31 with the new rule.
  No wake was lost, and the 7 new ones were calls. 2.4 h is not enough to prove the rate of false wakes.
- The second way is new on the MK1 too. It only adds wakes there, and it is not measured.
- The nightly measure of the wake word threshold does not know the first way. It does not count its false wakes.
- The room report of the MK2 now tells that music plays. Then the VM does not take the room for a quiet room.
- An Advanced switch overrides the default.

## 6. Open items

1. **Volume control of a new satellite.** Music Assistant offers only the entities that you chose in the settings of its Home Assistant provider.
   Choose the volume number of a new satellite there once. A satellite with no copy has nothing to write: set the volume control in the player settings by hand.
2. **Group "Todo Lugar".** The group and its members are manual. The copy does not hold them.
3. **Equalizer.** Equalizing per satellite is a manual procedure in the house tools. It is not in the copy.
4. **Satellites in use.** The migration writes the MAC in use at that time. If Music Assistant knows another MAC, a new player appears.
   Check the player id after the update (promotion gate of v0.5.1).
