# Satellite error light

This page tells when a satellite shows its error light, what the light looks like, and when it goes off.
It also tells when a conversation ends with the short error light and the error sound.

Status: v0.6.1 (branch `feat/system-ota-python-server`). Last change: 30/12/2026.
Code: `satellite/program/ring.py`, `satellite/program/maestro.py`, `voice_gateway/satelite_modo.py`, `agents/satellite/friday_satellite_agent/server_watch.py`,
`agents/satellite/friday_satellite_agent/system_ota.py`, `agents/satellite/friday-error-light`,
`agents/satellite/friday-system-apply`.
Spec: `docs/superpowers/specs/2026-12-23-system-ota-design.md` §12.

## Names

| Name | Meaning |
|---|---|
| Error light | The light of a fault that stays. It is not the short light of an error sound. |
| Short error light | The same red light for 5 s, with the error sound. |
| Model | The voice model at Google. The VM connects to it for each conversation. |
| Program | The satellite program. It draws the light of the satellite. |
| Agent | The second service of the satellite. It tells the program about faults that the program cannot see. |
| System OTA | The automatic update of the software of others on a satellite: system packages and Python libraries. |
| Independent light | A small script, `friday-error-light`, that draws the light when the program does not answer. |

## 1. Causes

**Done.** Three causes start the error light. The light goes off only when no cause stays.

| Cause | On | Off |
|---|---|---|
| Server down | The agent cannot reach the VM 3 times in a row, one time each 60 s. She also says it one time. | The first check that reaches the VM. |
| No network | The satellite has no network for 2 minutes. | The network comes back. |
| System OTA failed | The result of the last installation is `failed` and the satellite is not well. The agent looks every 120 s. | The satellite is well again. |

- A System OTA that goes back to the old packages, and works, shows no light. Reason: a satellite that works shows no error.
- A System OTA that changes nothing (`refused`) shows no light.
- "Well" means: the program answers, a wake word is loaded, the network is there and the microphone is at real time.
- At each start, the satellite first tries to repair a `failed` result. It finishes the packages that are unpacked.
  It does this only if `dpkg` is not clean, or if the failure stopped in `apt` or on the way back.
  It does not run `apt`, and it does not change a version.
- Then the satellite looks again at the result.
- The result becomes `went_back` if the old packages are back, `dpkg` is clean and the program works.
- The agent repeats the message, so a program that starts again gets the light again.

## 2. The look

**Done.**

| Board | Look |
|---|---|
| MK2 (XVF3800) | One red pulse of 2 s, then low red. A new pulse comes every 30 s. |
| MK1 (Jabra) | The blinking alarm light. The red light of the Jabra exists only for mute. |

A conversation, an alarm and an update have priority over the error light.

## 3. When the program does not answer

**Done in the code.** A failed System OTA can leave the program unable to start. Then the independent light draws it.

1. The installation helper starts the script when an installation ends as `failed`.
2. It also starts the script at each start of the satellite while the result stays `failed`.
3. The script waits 60 s for the program. Then it checks every 10 s.
4. It draws only while the program does not answer.
5. When the program answers, the script asks it to draw its light again (the command `ring_redraw`).
   Then the script looks every 60 s.
6. If the program stops to answer, the script draws again.
7. The script ends when the result is no longer `failed`.
   If its light is on at that time, it asks the program to draw. Without an answer, it turns the light off.

- A program that does not know `ring_redraw` answers `ok: false`. Then the script turns its own light off.
  It does not do so when the program is muted or already shows this error.
- `ring_redraw` uses the local port and the password of the other commands.

- The script uses only the system Python and `python3-usb`. It uses nothing of a release, which can be the broken part.
- On the MK2 it draws low red with no pulse.
- On the Jabra it first records 1 s of sound. It writes only when it hears sound.
  Reason: a write with no mute bit opens a muted microphone.
  After a silent record, it records again only after 60 s. Reason: the program cannot open a microphone in use.
- Without a supported board, or without `python3-usb` for the MK2, it writes one log line and ends.
- Without a kernel there is no light.
- No satellite proved this section yet.

## 4. A conversation that fails

**Done** (owner, 28/12). The satellite plays the error sound and shows the short error light in these cases:

| Case | When |
|---|---|
| The satellite cannot connect to the VM, or loses it | At once. The connection attempt has a limit of 8 s. |
| The VM is not connected to the model, and nobody answers the person | At the end of the wait for her answer. This is 8 s after the person stops. |
| The VM is not connected to the model, and she cannot say an answer of the brain | 8 s after the brain gives the answer. |
| The VM is not connected to the model, and she cannot say a reminder | 20 s after the conversation opens. |

- The VM tells the satellite if it is connected to the model: at the start of the conversation and at each change (`model_ready`).
- Reason: she can also choose to stay quiet, for example when the speech is not for her. That is not an error.
  Without the message of the VM, the satellite cannot tell the two cases apart.
  On 28/12, four requests to the MK2 ended with no answer and no error. The internet of the house was slow.
- If the model connects after the person stops, her 8 s start at that moment.
- The conversation closes with no error if the satellite hears no speech, or if the person cut her.
- "Friday" with no request counts as speech. With the model away, it also ends with the error.
- The record of the conversation has `como_fechou: model_unreachable` for the last three cases.
- With an older VM or an older satellite program, the conversation closes as before.
- Not measured in the house yet.

## 5. Open items

1. **A `failed` result can stay on a satellite that works.** The light is off, but no new installation starts.
   A start of the satellite changes the result only if the old packages are back. If not, a person must look.
2. **Jabra and a program that runs but does not answer.** It can hold the microphone. Then the script writes no light.
3. **A program that answers and an agent that does not run.** Nothing tells the program about the failure. There is no light.
4. **She is connected to the model, but the model gives no answer.** The satellite takes it as her choice to stay quiet. There is no error.
