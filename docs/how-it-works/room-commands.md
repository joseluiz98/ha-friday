# Commands for another room

This page tells how a person in one room controls the satellite of another room, and what a taught routine can hold.

Status: after v0.5.2 (branches `feat/room-commands` and `fix/desk-check-findings`).
The key `do_not_disturb` is in branch `feat/english-names`. It is not in a release. Last change: 27/12/2026.
Code: `voice_gateway/rooms.py`, `voice_gateway/bot.py`, `voice_gateway/satelite_modo.py`, `voice_gateway/voice_skills.py`.
The satellite program does not change.
Spec: `docs/superpowers/specs/2026-12-22-room-commands-design.md`.

## Names

| Name | Meaning |
|---|---|
| Own room | The room of the satellite that holds the conversation. |
| Other room | The room of a different satellite. |
| Room name | The room of a satellite in the satellite registry of the VM. A satellite with no room uses its id. |
| Local port | The HTTP port of the satellite program. The VM sends commands for another room to it. |
| Message | A text that F.R.I.D.A.Y. speaks one time in another room (`say_in_room`). |
| Do not disturb | The setting that stops a satellite from speaking on its own (`do_not_disturb`). |
| Taught routine | A list of steps that a person taught by voice. |

## 1. How a room is found

**Done.** The request can name a room. Without a room, the command applies to the own room, as before.

- Capital letters, accents, punctuation and Portuguese articles such as "no" and "na" do not count.
- An equal name wins. If no name is equal, a name that holds all the words of the other also matches.
- The own room wins a shared name (spec 22/12).
- One exception: a timer request with a kept timer id goes to the room of that timer (§4).
- If no room matches, or more than one other satellite matches, nothing changes. The result lists all the rooms.
- A result from another room always names the room. Nobody here hears a confirmation there, so she tells the result.
- At the start of each satellite conversation, she gets the names of the other rooms.

## 2. How a command reaches the other satellite

**Done.** This section is for volume and timers.

1. The VM reads the status at the cable address. If that address does not answer, it reads at the Wi-Fi address.
2. The search for an address has a limit of 2.5 s.
3. The VM sends the command one time, to the address that answered.

- **Reason:** if only the answer is lost, a second send changes the volume two steps or makes two timers.
- If no answer comes, the result says that there was no answer from that room.
- It also says that nobody knows if the change applied. The command can have run.
- An interruption does not stop a change that began. This also applies to do not disturb and messages.

## 3. Volume

**Done.** A volume request for another room changes the volume of that satellite.

- It accepts the same values as in the own room: 1 to 10, a percentage, or one step up or down.
- That satellite plays its volume sound. The satellite in the own room does not change and plays no sound.
- **Volume for the whole house does not exist** (owner, 22/12). The volume of the Echo and the TV is not part of this.

## 4. Timers

**Done.** A person can make, ask about and cancel a timer in another room. The timer lives and rings in that room.

- The conversation keeps the room of each timer that it made or listed in another room.
- A later request with the id of that timer goes to that room, also when the person does not name the room.
- A named room wins over the kept room. A new conversation keeps no rooms.
- If that satellite left the registry, the request goes to the own room.

## 5. Do not disturb and the whole house

**Done.** A person can turn do not disturb on or off for one other room, or for the whole house.

- The VM reads the state of each other satellite, at the cable address, then at the Wi-Fi address.
- It writes only if the state is different.
- A satellite that changes plays its do-not-disturb sound.
- "Casa toda" (the whole house) exists only for do not disturb.
- The result groups the rooms: changed, already in that state, and no answer.
- A satellite with no answer does not stop the others. Its state is not confirmed.
- "Casa toda" wins over a named room. A room name that does not match changes nothing, also with "casa toda".

## 6. Message to another room

**Done.** F.R.I.D.A.Y. speaks a message one time in another room. It uses the announcement path and its speech voice.

- The person must name another room. A message for the own room is refused: the person is already there.
- **A satellite with do not disturb on does not play the message.** She tells the person who asked (owner, 22/12).

| Answer of the satellite | What she can tell |
|---|---|
| It plays now | The message is playing. |
| It is busy | The message plays after the current activity. |
| Do not disturb is on | The message did not play. |
| No answer yet | Not confirmed. The VM tries again for up to 5 minutes. |
| Other | The message did not play. |

## 7. Taught routines

**Done.** A routine sets the volume of the room where it runs (spec 22/12).

- A volume step that names a room is refused when the routine is saved. This also applies to the name of the own room.
- A volume step with no room, or with an empty room, is valid.
- A volume call that named a room is not in the list of demonstrated calls that goes to the brain.
- A routine can hold timer, do-not-disturb and message steps. `run_skill` reports them as not run.
- She can then call those tools herself, with the rules of this page.

The closing volume is the volume step after the last step that `run_skill` runs. Steps that it does not run do not count.

- It applies when her answer ends. If a person cuts the answer, it applies at once.
- If a person changed the volume on the device or in Home Assistant after the routine started, the satellite skips it.
- This rule does not see a volume that a person asks for from another room.

## 8. Logs

| Journal line of the voice gateway | What it holds |
|---|---|
| `[<session>] <tool> sat=<satellite> -> <result>` | A command for another room, or for the whole house. |
| `[<session>] <tool> sat=None -> <result>` | A room that did not match, or a message for the own room. |

## 9. Open items

1. **Not tested in the house.** The spec has the live test with the owner: from the living room to the office and back.
2. **Stop of a ringing timer matches rooms in a different way.** `parar_timers` needs the equal room name. Section 1 does not apply to it.
3. **"Casa toda" does not confirm the own room.** The VM sends the change to that satellite and does not wait for an answer.
