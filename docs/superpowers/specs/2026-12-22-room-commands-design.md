# Commands for another room: design

Status: approved by the owner on 22/12/2026. Not built.
Plan: `docs/superpowers/plans/2026-12-22-room-commands.md`.

## What the owner wants

From one room, a person controls F.R.I.D.A.Y. in another room, without the brain. On 08/12 one do-not-disturb change for
another room went through the brain and took 51 s.

| Request | Result |
|---|---|
| "volume 5 no escritório" | The volume of that satellite changes |
| "timer de 10 minutos na sala", "quanto falta na sala", "cancela o da sala" | The timer lives and rings in that room |
| "não perturbe no escritório", "não perturbe na casa toda" | One satellite, or all of them |
| "avise no escritório que o almoço está pronto" | The message plays in that room |

Not in this change: volume for the whole house (owner, 22/12), a live talk between rooms, the volume of the Echo and the TV.

## Approaches

1. **A `comodo` field in the tools that exist, plus one new tool for the message (chosen).** The voice already has about 40
   tools; `parar_timers` already works this way.
2. New tools for each command. More text in each conversation, and two tools for one action.
3. Home Assistant entities through the MCP. The names of the settings mix with house devices, and a message has no entity.

## Rules

- No room in the request: this room, exactly as today, with the beep and no spoken confirmation for the volume.
- A room that matches one satellite acts there. No match, or more than one, changes nothing and returns the room names.
- The result always names the room. In another room nobody here hears the beep, so she tells the result.
- "Casa toda" exists only for do-not-disturb. A room that does not answer is named in the result; the others still change.
- A message for a room with do-not-disturb on does not play, and she tells the person who asked (owner, 22/12).
- A message for the room of the conversation is refused: the person is already there.
- A timer that was made or listed for another room in this conversation keeps its room. "Cancela" with its id goes there.
- A volume with a room cannot be a step of a taught routine. A routine sets the volume of the room where it runs.

## Parts

- New `voice_gateway/rooms.py`: finds the room, sends a command, sets do-not-disturb, plays a message.
- `voice_gateway/satelite_modo.py`: descriptions, and one fact in the context: the other rooms.
- `voice_gateway/bot.py`: the fields, the new tool, the handlers. `voice_gateway/voice_skills.py`: the routine rule.
- New page `docs/how-it-works/room-commands.md`.
- The satellite program does not change. Its local port already accepts these commands (`POST /command`, `PUT /config`,
  `POST /announce`). So the change goes to the server only.

## Live test with the owner

From the living room to the office and back: volume, timer (make, ask, cancel, ring), do-not-disturb on and off, the whole
house, a message, a message with do-not-disturb on, and each command with no room.
