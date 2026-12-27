# Final test for 1.0.0

This page is the test that the owner does before the tag `v1.0.0`. The rule is in [releasing.md](releasing.md#which-number-to-bump).
The test asks one question for each of the three anti-goals of the Home Assistant integration (owner, 29/10/2026):

| Part | Anti-goal, in the words of the owner (translated) | What proves that it did not happen |
|---|---|---|
| A | "If the voice stops working because of it" | One week of use, and five checks |
| B | "If I do not find actions or options that I want to do or change" | The owner finds each option without help |
| C | "If it is counter-intuitive" | The owner says what each control does before a touch |

Status: accepted by the owner (26/12). The test did not start. Last change: 26/12/2026.
Spec: house document `2026-10-29-friday-ha-integration-design.md` §2 and §4 (not in this repository).
Plan: house document `2026-10-29-friday-ha-integration.md`, Task 20 Step 4 (not in this repository).

## Before the test

- [ ] The names and removals of [names-before-1.0.0.md](evolution/names-before-1.0.0.md) are in a stable release. The owner decided them on 26/12.
- [x] Each gap of the table below has a decision (owner, 26/12).
- [ ] The server and all satellites run the same stable release. Write it here: `v_____`.
- [ ] No release goes out during the week. If one must go out, the week starts again.

The code of `v1.0.0` is then the code that passed the test, with a new number.

### Gaps against the spec (§4)

The owner approved the list of §4 as "everything in the first version" (29/10). These items are not complete.
"Out" means: the owner removes the item from the scope of 1.0.0.

| # | Item of §4 | State on 24/12/2026 | Proposal | Decision |
|---|---|---|---|---|
| G1 | Simple equalizer (bass, mid, treble) | The code is there. No satellite has the audio plugin, so the controls do not appear. The live test ([SPIKE.md](../agents/satellite/eq/SPIKE.md)) has no result. | Out. Music Assistant has an equalizer for each player. | Out of 1.0.0 (owner, 26/12). Still wanted: [satellite-equalizer.md](evolution/satellite-equalizer.md). |
| G2 | Change of the embeddings model | The integration refuses it. The reason was found in OpenClaw 2026.9.9 and not checked again in 2026.11.6. | Out. Show the model, as today. | Out (owner, 26/12). |
| G3 | Speaking rate and brief mode | The two options are in the settings. Nobody measured their effect. The measurement costs money. | Keep. Judge them by ear in part B. | Keep (owner, 26/12). |
| G4 | Buttons "Restart Voice Gateway" and "Restart Brain" | They do not exist. The [README](../README.md#restart-and-reboot-actions) gives the technical reason. The spec permits this. | Out. "Restart F.R.I.D.A.Y." does the job. | Out (owner, 26/12). |
| G5 | Room temperature and humidity | The entities are there, with no source. The two rooms have no sensor. | Buy a sensor for each room, or out. | Out (owner, 26/12). The entities stay ready for a sensor. |
| G6 | Age of the essentials backup, on the server device | Home Assistant has it as a sensor of the house, not of the server device. | Out. The house sensor stays. | Out (owner, 26/12). |

## Part A: the voice does not depend on the integration

### A1. One week of use

Use F.R.I.D.A.Y. as usual for 7 days. Write each problem with its day and hour.
After the week, the maintainer reads the logs of the server and the satellites and finds the cause of each interruption.

- [ ] Pass: no interruption of the voice has the integration as its cause.

Start: `__/__`. End: `__/__`. Problems: `____________________`

### A2. The integration is off

1. Open Settings, Devices & services, F.R.I.D.A.Y. Disable the integration.
2. In each room, say the wake word and ask for the time.
3. In each room, set a timer of 1 minute and let it ring.
4. Enable the integration again.

- [ ] Pass: she answers and the timer rings in each room. After step 4, all entities come back with their values.

### A3. Home Assistant is off

Do this at a restart of Home Assistant that is necessary for another reason. A restart stops the automations of the house.

1. During the restart, say the wake word and ask a question that is not about the house.
2. Ask her to turn on a light.
3. After the restart, ask for the light again.

- [ ] Pass: she answers step 1. In step 2 she does not say that the light is on. Step 3 turns it on.

### A4. The main switch

1. Turn off the switch "F.R.I.D.A.Y." of the server device. Say the wake word in each room.
2. Restart the integration (menu of the integration, Reload).
3. Turn on the switch. Say the wake word in each room.

- [ ] Pass: no satellite answers in step 1. After step 2 the switch is still off. Each satellite answers in step 3.

### A5. The volume is the same everywhere

This is a condition of the owner (29/10): the button, the voice and Music Assistant show one volume.
Play music on the satellite. After each change, wait 10 s. Then read the volume in Home Assistant and in Music Assistant.

| Change made with | MK1 (Jabra) | MK2 (XVF3800) |
|---|---|---|
| The buttons of the satellite, 3 steps | [ ] | does not apply |
| The voice: "volume 5", then "louder" | [ ] | [ ] |
| The slider of Music Assistant | [ ] | [ ] |
| The number "Volume" in Home Assistant | [ ] | [ ] |

- [ ] Pass: each time, the sound changes, the two screens show the same percent, and the value does not go back.

## Part B: find each option

Do not read the answers at the end of this page before you finish. Nobody helps you.
Start at the F.R.I.D.A.Y. page of Home Assistant. For each line, find the place. Do not change anything, except where the line asks for it.
Write one number for each line:

- **1**: you found it at the first place.
- **2**: you looked in more than one place.
- **0**: you did not find it.

| # | Find how to ... | Result |
|---|---|---|
| B1 | choose the model of the voice | |
| B2 | choose another voice for her | |
| B3 | make her speak faster (try it, and listen) | |
| B4 | make her answers shorter (try it, and listen) | |
| B5 | set the most money to spend in a month | |
| B6 | see the cost of today, and which part the brain used | |
| B7 | see the cost that this month will probably have | |
| B8 | see if the server has free memory and disk | |
| B9 | see when the last backup of the machines ran | |
| B10 | see if the brain is ready | |
| B11 | restart all of F.R.I.D.A.Y. | |
| B12 | restart the virtual machine | |
| B13 | set the volume of the alarms, not of her voice | |
| B14 | make an alarm start low and get louder | |
| B15 | stop the sounds at the start and the end of a turn | |
| B16 | turn off one wake word on one satellite | |
| B17 | make one satellite less easy to wake | |
| B18 | stop her from whispering when you whisper | |
| B19 | stop the microphone from opening again after her answer | |
| B20 | set how long the microphone stays open after her answer | |
| B21 | set how low the music goes while she speaks | |
| B22 | set how fast the music comes back | |
| B23 | turn off only one satellite | |
| B24 | restart one satellite | |
| B25 | move a satellite to another Wi-Fi network | |
| B26 | see the Wi-Fi signal and the temperature of a satellite | |
| B27 | choose where the room temperature comes from | |
| B28 | see how many times a satellite woke today, and why it refused a call | |
| B29 | see who changed the volume the last time: the screen, an automation or the voice | |
| B30 | download a file with the diagnostics of a satellite | |
| B31 | move a satellite to another room | |

- [ ] Pass: no line has **0**.
- Each **2** goes to part C as a possible bad name or a bad place.

Which option did you want and not find in this list? `____________________`

## Part C: nothing is counter-intuitive

1. Open the page of the server, then the page of each satellite.
2. For each control and setting, say aloud what it does. Do this before you touch it.
3. Compare with the help text or [satellite-settings.md](satellite-settings.md).
4. Do the same in the settings of the integration and in "Advanced" of a satellite.

| Name on the screen | What you thought | Correct? | Better name or place |
|---|---|---|---|
| | | | |

Look at these with care, because they are close to each other or say little:

- "Voice Program" on a satellite, and "F.R.I.D.A.Y." on the server.
- "Reboot", "Reset network" and "Forget home".
- "Alpha promotion", which is the name of a sensor and of a switch.
- "Beam lock", "XVF3800 delay", "Learn TV direction" and "Calibrate voice check".
- "Gemini cost ...", which also counts Claude.

- [ ] Pass: no control does something that you did not expect. Each bad name is corrected, or you accept it.

A change of a name on the screen does not change the entity id. It is not a breaking change, so it can also come after 1.0.0.

## Result

| Part | Pass or fail | Date | Note |
|---|---|---|---|
| A | | | |
| B | | | |
| C | | | |

If a part fails, correct the problem in a `0.x` release and do that part again. A correction in the voice path also starts the week of A1 again.

When the three parts pass and the owner approves:

1. One PR sets the version to 1.0.0, writes its release notes and removes the "Before 1.0.0" table from [releasing.md](releasing.md).
2. The owner approves the merge and the tag `v1.0.0`.
3. The release goes through alpha and stable, as all releases.

## Answers of part B

| # | Place |
|---|---|
| B1 | Integration, Configure, "Models, voice and budget", first screen |
| B2, B3, B4 | The same path, second screen |
| B5 | The same path, third screen. Also the number "Gemini monthly budget" of the server |
| B6, B7 | Server device, sensors "Gemini cost ..." |
| B8 | Server device, Diagnostic: "Memory Usage" and "VM disk" |
| B9 | Server device, Diagnostic: "Proxmox backup job last run" |
| B10 | Server device, Diagnostic: "Brain ready" |
| B11 | Server device, button "Restart F.R.I.D.A.Y." |
| B12 | Server device, Diagnostic: button "Reboot VM" |
| B13, B14 | Satellite device, Configuration: "Alarm volume" and "Alarm ramp" |
| B15 | Satellite device, Configuration: "Turn sounds" |
| B16, B17 | Integration, the satellite, Reconfigure, "Advanced": mode and threshold of each wake word. A higher threshold makes it less easy to wake |
| B18 | Satellite device, Configuration: "Whisper mode" |
| B19 | Satellite device, Configuration: "Follow-up mode" |
| B20 | Integration, Configure, "Conversation": "Follow-up window" |
| B21 | Satellite device, Configuration: "Ducking level" |
| B22 | Integration, the satellite, Reconfigure, "Advanced": "Ducking restore delay" |
| B23 | Satellite device, Configuration: "Voice Program" |
| B24 | Satellite device, Configuration: "Reboot" |
| B25 | Integration, the satellite, Reconfigure, "Change Wi-Fi" |
| B26 | Satellite device, Diagnostic: "Wi-Fi signal" and "CPU temperature" |
| B27 | Integration, the satellite, Reconfigure, "Room sensors" |
| B28 | Satellite device, Diagnostic: "Activations today" and "Rejected today". The cause is in the event "Activation" |
| B29 | Satellite device, Activity |
| B30 | Satellite device, menu of the device, "Download diagnostics" |
| B31 | Integration, the satellite, Reconfigure, "Connection": "Area" |
