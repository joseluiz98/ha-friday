# Satellite settings: the long version

The settings dialog of each satellite (gear → Advanced) keeps its help texts short. This page holds what does not fit there.
It is the one place for the key, the meaning, the default and the fallback of these settings.
The how-it-works pages tell what each mechanism does, and link here.

Status: v0.5.2 (branches `fix/desk-check-findings` and `feat/system-ota-packages`).
The English key names are in branch `feat/english-names`. It is not in a release. Last change: 27/12/2026.
Code: `agents/satellite/friday_satellite_agent/capabilities.py` (keys and ranges in Home Assistant),
`satellite/program/configuracao.py` (Pi keys, defaults and limits),
`satellite/program/config_names.py` (English names and old names).

## Names of the Pi keys (English and old)

**Done in the code** (names in English: owner, 26/12). The Pi keys are in `/etc/friday-satelite/config.json`.
The local port of the satellite (port 8700, `/config`) reads and changes the same keys.
The satellite program keeps its old, Portuguese names in its code.

- The satellite writes each renamed key two times in the file: under the English name and under the old name.
  The port password is the exception (see below).
- The local port also shows the two names.
- Reason for the two names: after a rollback, an older program still finds each value (spec 26/12).
- If the two names have different values in the file, the old name wins. Only an older program causes this.
  Thus, to change the file by hand, change the old name.
- The local port accepts a change under one name, old or English. It refuses a request that gives one setting under the two names.
- The names inside `extra_wake_words` and `sounds` are also English. The modes of a wake word are `active`, `shadow` and `off`.
- `volume_sons` is gone, because the program never used it. It leaves the file at the next write.
- A later release deletes the old names ([remove-old-setting-names.md](evolution/remove-old-setting-names.md)).
- The port password is the exception: the file holds it under its old name only, `senha_porta_local`.
  Reason: after a rollback, the older program shows every key of the file except its password. An English copy would go out in clear.
  The program also understands `local_port_password` in the file. The local port never shows or changes the password.
- `house.json`, written by the image, keeps the old name `endereco_friday` for now. The agent (`server_watch.py`) and the upload script read it.
- A request under an old name must also have old names inside it. For example, `palavras_extras` takes `nome` and `modo`, not `name` and `mode`.

The list of all renamed keys is in [names-before-1.0.0.md §2](evolution/names-before-1.0.0.md#2-settings-of-the-satellite-configjson).

## Update channel (`ota_channel`)

**What it does.** The channel of the satellite for both kinds of update: the OTA (our software) and the
[System OTA](how-it-works/system-ota.md) (the software of others). Values: `stable` and `alpha`. Default: `stable`.

- `alpha` gets each update first.
- `stable` gets an update after its proof in alpha.

The `Automatic updates` switch of the server also controls both.

## End-of-speech pause (`end_of_speech_pause`, Pi key `end_of_speech_pause_s`)

**What it does.** The pause after which the satellite ends a turn by itself. Default 0.8 s. Range 0.5 to 2.0 s.
In a conversation that uses the turn protocol, the VM decides the end of the turn. This pause then only restarts the count of the continuous sound cutoff.
The satellite uses it in the other conversations, and when the VM does not answer the protocol in time.
The rule is in [voice-turns-and-identity.md §1](how-it-works/voice-turns-and-identity.md#1-end-of-turn).

## Continuous sound cutoff (`continuous_speech_limit`, Pi key `speech_max_s`)

**What it does.** The satellite ends the conversation when it hears sound with no pause for this many seconds.
It does this only while she does not speak and no request waits for the brain.
It exists so that TV, music or noise that the speech detector takes for a voice does not keep the microphone open.
Default: 15 s. Range: 0, or 5 to 120 s. Origin: R13 of the satellite media spec (21/10).

**How the count works.**
- The count starts when the detector hears speech start. It starts again at each pause of the length of "End-of-speech pause" or more.
- Speech that started before the conversation opened (one breath: "Friday, turn on the…") counts. Speech that started during her answer counts too.
- Sound that continues from the last conversation into the next one counts too. It does not teach the listening direction.
- A request that still waits for the brain is never cut by this limit.
- In two-beam mode, the voice of the caller starts the count again (see below).

**The trade-off.**
- The detector can miss the short pauses of a long dictation. On 10/11 the limit cut a 15 s dictation of a reminder. Thus the office satellite (MK1) uses 0 (house setting).
- **0 = off.** No dictation is cut. But a sound that never pauses (TV) keeps the conversation open until she ends it. This is an open problem: see [continuous-sound-cutoff.md](evolution/continuous-sound-cutoff.md).
- A higher value (for example 30 s) keeps most dictations. It still closes on TV, but later.

## Two-beam listening (`two_beam_listening` and six related keys)

**What it does.** On XVF3800 boards the satellite listens with two beams during a conversation.
Beam A points at the person who called her. Beam B points at the TV.
Speech from the TV beam does not reach her and does not keep the conversation open.
The mechanism is in [direction-of-arrival.md §6](how-it-works/direction-of-arrival.md#6-two-beam-listening-mk2).

Default: on. It needs "Only the wake word interrupts" (`only_wake_word_interrupts`) on, and an XVF3800 board.
The six related keys are `tv_azimuth`, `tv_elevation`, `caller_margin`, `tv_margin`, `caller_silence` and `turn_ceiling`.
In two-beam mode the "Beam lock" setting (`beam_lock`) has no effect.

**When it is not used.**
- The settings do not allow it: the board is not an XVF3800, the switch is off, or "Only the wake word interrupts" is off.
  The journal line `two_beam_config` gives the reason in `why_not` (`board`, `off`, `only_word_off`).
- The conversation does not allow it: whisper mode, or no wake word opened it.
  Then the satellite behaves as in v0.4.6: the continuous sound cutoff applies, and nothing is filtered by direction.
- The lock on the caller fails. Then the mode is `pi_unlocked`: the Pi still controls the turns, with no direction filter.
  This is the default ("Satellite turns without beam lock", `pi_turns_without_lock`, on). With that switch off, the satellite behaves as in v0.4.6.
- The journal line `two_beam_mode` gives the reason of each conversation in `reason`. The entity attributes do not show it.

**Learn TV direction.** The "Learn TV direction" button listens while the TV plays, for about 40 s.
It works only when the satellite is idle. It stores `tv_azimuth` and `tv_elevation`.
- `tv_azimuth`: degrees as the board sees them, −1 to 359. −1 = no TV (the default).
- `tv_elevation`: 0 to 80 degrees, default 0.
- The `TV direction learn` event reports `stored` or `refused`. The reasons to refuse are:
  - `too_few_frames`: the room is too quiet (it needs 40 frames);
  - `spread`: the sound has no stable direction;
  - `near_caller`: the direction is less than 45° from where callers usually stand;
  - `aborted`: a conversation started;
  - `error`: a USB failure, or a failure to store the result.
- The board goes back to idle at the end. You can also set the two values by hand.

**The margins.**
- `caller_margin` (dB, default 3.0, 0 to 20): the caller beam must be this much louder than the TV beam. Then the sound counts as the caller.
- `tv_margin` (dB, default 6.0, 0 to 20): the TV beam must be this much louder than the caller beam. Then the sound counts as the TV. TV sound never counts as speech.
- Between the two margins the sound is undecided. It counts as speech, so it can keep the turn open.
- `caller_silence` (s, default 1.5, 0.5 to 5): after this time without the caller voice, undecided sound stops counting as speech. The normal pause then ends the turn.
- Larger margins decide less often, and they are wrong less often.

**The turn ceiling.** `turn_ceiling` (s, default 60, 10 to 300) is the longest single turn.
Longer speech is split in two, and the conversation goes on. It is not cut.

## XVF3800 values (`beam_lock` and `xvf_sys_delay`)

Only XVF3800 boards have these two settings. They are in the Advanced step of the settings dialog, and they have no entity.
Reason: with two-beam listening, "Beam lock" has no effect, and the delay is an engineering value (spec 26/12).

- "Beam lock" (`beam_lock`): the listening beam stays on the caller.
  The mechanism is in [direction-of-arrival.md §2](how-it-works/direction-of-arrival.md#2-beam-lock-and-release).
- "XVF3800 delay" (`xvf_sys_delay`): the audio delay of the board, in samples. Range 0 to 256; the factory value is 12.
  A wrong value makes the echo cancellation worse.

## Volume (the `volume` number, Pi keys `volume_pct` and `volume`)

**What it does.** One volume for each satellite, 0-100%, for voice and music together. Each percent from 1 to 100 has its own loudness.
The board goes to its nearest level at or above the requested loudness. An ALSA softvol named `Fine` (−6 to 0 dB) lowers the rest.
- Jabra: 12 levels, 4 dB apart, one for each ring LED.
- XVF3800: 61 levels, 1 dB apart.

Ducking of the music while she speaks is a different control (`Music`, below).

**What you will notice.**
- The Jabra ring still shows steps: 70% and 77% light the same LEDs and sound different.
- The percents 0, 9, 18, 27, 36, 45, 55, 64, 73, 82, 91 and 100 sound as the old positions 0-11.
  On the XVF3800, position 0 is 4 dB below 9%. Below 9% the sound gets quieter. The volume never mutes.
- "Volume 1-10", "louder", "quieter" and the Jabra buttons move one step.
- `volume` in the Pi configuration is the position (written 1 to 11). It is there so that a rollback to an older release gets a near volume.
- After a rollback, the music player keeps the new audio chain until it starts again. Voice and music can differ by up to 4 dB until then.

**Music Assistant.** Use the volume number of the satellite, or a house copy of it, as the volume control of the player.
Keep the volume of the player itself at 100. A notification in Home Assistant tells you to do this.

**Which player is the satellite's (automatic).**
- The integration finds the Music Assistant player that has a network MAC of the satellite. It records it as the player of the satellite.
- For a new link, it names the player after the room: `media_player.friday_<room>`, device `F.R.I.D.A.Y. <room>`. It does not rename a player that you named.
- It puts the player in that area and exposes it to Assist. If you move the satellite to another area, its player moves too.
- It keeps a player that works. It replaces a missing or unavailable player when another player of the same satellite is available (for example after a change from cable to Wi-Fi).
- If the player is the one of another connected satellite, it goes back to the player of its own board. This occurs when two boards or two SD cards change places. The names stay, and the areas follow the satellites. The settings of one player are not copied to the other.
- It does this only when the other satellite is connected and its own player is available. A player that belongs to no satellite is your choice, so it stays.
- It tries again when the satellite connects, when a player appears, 60 s after start and every 10 minutes. There is no time limit.
- It matches the MAC as a device identifier (Music Assistant 2.11) or as the output id (older versions).
- Each satellite has a fixed client id, so its player does not change at a reboot. See [satellite-music.md](how-it-works/satellite-music.md#2-the-identity-of-the-player).
- It keeps a copy of the own values of the player (name, icon, volume control, mute control, volume limits). If the player is made again, it writes them back. A new player with no name gets `F.R.I.D.A.Y. <room>`.
- The volume control is written back from the copy. For a satellite with no copy it stays manual, and the notification says so. The satellite volume number must be chosen in the Home Assistant provider of Music Assistant first.
- Group membership stays manual.

## Music ducking (the `ducking` switch, `ducking_level` and `ducking_restore`, Pi keys `music_duck_percent` and `music_restore_s`)

**What it does.** While she speaks, listens or plays a sound, the satellite lowers the music to `ducking_level` percent.
It changes the `Music` control, not the volume.
`ducking_restore` seconds after the last sound, the music goes back to 100%.
During a long wait for an answer, the music also goes back:
[voice turns and identity §1.3](how-it-works/voice-turns-and-identity.md#13-sentences-while-the-brain-works).
- `ducking_level`: 1 to 50%, default 15, the same on every board.
- `ducking_restore`: 0 to 10 s, default 1 s.

**The range.** The maximum is 50%. The `Music` softvol is linear in dB over 40 dB.
Thus 15% is −34 dB, 25% is −30 dB and 50% is −20 dB. At 50% the music keeps about a tenth of its level while she speaks.
A higher level lets the microphone hear more of the music during a turn.
If she hears wrong words or ends turns early with music on, lower the level.
Home Assistant offers the range that the satellite reports. The Pi refuses a value above 50.
A value above 50 in the saved settings of the satellite (edited by hand) counts as 50.

**The switch.** Off: the satellite does not change the music. On the Pi, off is `music_duck_percent` 0.
The switch keeps the last level and turns on with it.
The "Ducking level" number is next to the switch on the device page.
If you move the number while the switch is off, ducking turns on. The switch shows on when the satellite has stored the level.
If you turn the switch off while the music is low, the music goes back to 100% at once.

**If the mixer write fails.** The satellite keeps the level it wants. It tries again each second until the music is correct.
It logs `music_duck_error` at the first failure, then at most each 30 s.

**When the program stops.** On a clean stop (`systemctl stop`, an update, or a fatal error) the satellite sets the music back to 100% before it exits.
It tries once. A failure is logged once as `music_restore_error` and does not hold the exit. With the switch off, it restores only music that it lowered.
A crash or a power cut cannot do this. The program sets the music to 100% again when it starts.

## Wake word threshold (`wakeword_<name>_threshold`, Pi keys `wake_threshold` and `wake_threshold_manual`)

**What it does.** The score that the wake word model must reach on the Pi. One value for each word on each satellite.
Range in Home Assistant: 0 to 0.99, step 0.01. The VM proposes the value, and the Pi applies it.
When and how are in [voice-turns-and-identity.md §2](how-it-works/voice-turns-and-identity.md#2-wake-word-threshold-pi).
For an extra word (for example "Sexta-feira") the Pi keys are `threshold` and `threshold_manual` in `extra_wake_words`.
A satellite older than 0.6.0 reports the setting as `wakeword_<name>_sensitivity`, and Home Assistant still accepts it.

**Automatic or manual.**
- A value that you set gets a manual mark. The automatic process does not change a value with this mark.
- To release it, set the field to 0 ("automatic"). The value in use stays until the process changes it. The help text under the field tells this (owner, 15/12).
- Only a **different** value sets the mark: a value typed in the Advanced form, or `friday.set_setting` from a service call or an automation.
- The same value again, or a save of the Advanced form with another field changed, sends nothing. A change smaller than 0.005 counts as the same value (owner, 16/12).
- The Pi writes the threshold with 2 decimals, the step of the field (owner, 16/12).
- A threshold with no mark counts as automatic. Thus at the v0.5.0 update all thresholds are automatic.
