# Silent check of announcements in sync

`silent_check.sh` runs the real `AnnounceStream` (`voice_gateway/`) on the VM, and the real `AnnouncePlayer`
(`satellite/program/`) with the player binary of the vault on two satellites. The output of the players is always
`null`, and the audio is digital silence. The check makes no sound.

## What it proves

1. Both players pair with the server.
2. Both players start the same announcement less than 1 s apart.
3. When one player is silenced, the other player plays to the end.
4. The silenced player connects again in 4 s or less, and gets no more audio of that announcement.
5. The next announcement plays on both players.
6. After a restart of the server, both players connect again without a new pairing.

It does not prove that a person hears the two rooms in sync. It does not run the satellite program.

## How to run

Do not run it during a conversation.

    FRIDAY_TEST_VM=user@vm SATELLITES="user@satellite-a user@satellite-b" tools/announcements/silent_check.sh

You need:

- SSH with a key to the three machines, and `python3` on the machine that runs the script and on each satellite.
- On the VM: `sudo docker`, the player of `vault/manifest.json` in the vault, and the image `friday:announce-test`
  (`FRIDAY_TEST_IMAGE` changes the image).

The run takes less than 60 s. It prints one line for each proof. The exit code is 0 only when all six are `ok`.

## What it touches

- VM: one folder of `mktemp -d`, one temporary container at a time with `--network host` and a free port from 18937,
  and one read of the vault. It does not touch the container `friday`, its port or its state.
- Each satellite: one folder of `mktemp -d`, one Python process and one player on port 8949. It does not touch the
  satellite program, the music player, the sound card or `/etc`.

The script removes the folders and ends the processes, also after a failure or Ctrl-C. A pairing token goes from a
satellite to the test server through SSH pipes and memory only.
