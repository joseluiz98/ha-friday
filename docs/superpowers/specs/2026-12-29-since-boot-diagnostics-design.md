# USB capture of the XVF3800, sensors of hardware problems, and voices that follow the microphone

Date: 2026-12-29. Size: project (satellite program and agent, server agent, integration, one migration, image).
Status: approved by the owner on 29/12, after two rounds on the sensors. All in one PR (owner).
Marks: **[owner]** = asked by the owner. **[call]** = decided by the designer.

## 1. What the 30 restarts were

Sources: the kernel log and the program log of both cards since November, the history of the event entity, and the
length of the ambient recordings against the clock (a slow capture leaves a short file). All 30 had the reason
`capture_slow`; none had `error -71`.

| When | Cause | State |
|---|---|---|
| 21/11 to 02/12, 20 | The program was slower than the sound: `overrun!!!` in the last minutes of the 12 checked (25/11 to 02/12). Not USB. One start of 29/11 also had the slow capture (17%). | Fixed in #73 |
| 05/12 to 07/12, 7 | Slow capture after the program opened the sound again. Files of those minutes: 16% to 20% of real time. On 07/12 a crash (`float32 is not JSON serializable`) made the program open it again and again. | Crash fixed on 07/12; slow capture fixed here |
| 28/12, 3 | The board left the USB (12, 13 and 11 drops in the boot), with a weak supply or plug. Each return opened the sound again. | Power: a house matter. Slow capture fixed here |

The numbers come from the history of the counter in Home Assistant. The first restarts (21/11 to 23/11) are older than the kept program log.

## 2. The slow capture, reproduced

On 29/12, one Pi 3 with the XVF3800 (firmware 48 kHz, 2 channels, high speed, one packet each 500 us each way):

| Test | `fiq_fsm_mask=0xF` (default) | `0xB` |
|---|---|---|
| Kill and open the capture, playback on | rate 0.18 at opening 11 | 75 openings, all 1.0 |
| Close both, open capture, then playback | rate 0.19 at cycle 3 | 37 cycles, min 0.99 |
| A second reader keeps the capture open | 79 openings, min 1.0 | not needed |

- In the slow state, a new opening stays slow. With the playback closed it was 1.0 once, and then the capture gave no data.
- Then nothing but a restart of the Pi helped: closing all, unbind and bind of `snd-usb-audio`, `authorized` 0 and 1.
  Unbind and bind of the controller (`dwc_otg`) crashes the kernel: **do not try it again**.
- Voltage was normal (`0x0`) in the second failure and in every run of the right column.
- Bit 2 of the mask is the FIQ path for high-speed isochronous transfers. Bits 0 and 1 (split transactions, which the
  full-speed Jabra needs) and bit 3 stay on.

**Approaches.** (a) The driver option: removes the cause, one line. **Chosen [call].** (b) A service that keeps the
capture open: also worked, but each opening at a boot or after a drop is still a risk, and it is one more service.
(c) The `dwc2` driver: not tested, a larger change for the Jabra.

## 3. USB watchdog

- A window counts once, and a program that starts again starts the count again.
- New: a program that answers for 180 s with no window at all = `capture_stopped`. Before, this state had no end.
  180 s: the first start after an update can build the wake word for up to about 120 s.
- The loop does not stop for good when the agent starts with another board.
- Monotonic clock for all of it: the clock of the Pi jumps after a boot. The event has the rate.

## 4. Sensors [owner]

Five, from the seven in use: **Undervolted**, **Undervoltage events today**, **Throttled** (now, with the reason),
**Limited by heat** (stays apart, only heat; the owner may remove it later) and **USB recoveries today**. The owner
chose "Undervolted" and knows that "undervolting" is also a wanted lower voltage.

"Throttled" was on for 121 h (MK1) and 203 h (MK2) from 20/12 to 29/12, always equal to "Undervoltage since boot".
The voltage was low for 0.1 h and 9.5 h of them. "Limited by heat" was never on without a low voltage.

`kernel_log.py` reads the kernel log once for undervoltage, USB drops and `error -71`. It keeps today's count over a
reboot, and the times of this boot as seconds since its start, because the Pi has no clock battery.

Rejected: a "since boot" sensor for each problem (the first draft; too many entities, owner).

## 5. Voices that follow the microphone [owner: works on either satellite, with the power on]

What was there: udev and `friday-audio-select` already changed the board, `asound.conf` and the programs. Home
Assistant already rebuilds the entities when the list of the agent changes. What was missing:

| Missing | Now |
|---|---|
| The agent read the board once | `mic_watch.py` starts it again after two rounds of 10 s |
| Voices, verifiers, thresholds and volume stayed | One set per board (`program/mic_sets.py`), one tar file each |
| A satellite had only what it learned | The upload sends the sets; `GET /v1/training/mic_set` gives the newest of a board |
| The VM filed every voice as Jabra (no `mic` file was ever sent) | The upload sends the `mic` file |

- Only `cadastro.json`, `atual/`, the verifiers and the settings move. The desk check of 29/12 found that the first
  version replaced the whole folder and lost the old recordings of the learning, and that two satellites that exchange
  microphones waited for each other until the nightly upload. Each one now sends its set first and asks 2 minutes later.
- The upload and the program share a lock. A save that overlaps a voice learning is thrown away.
- The set in use keeps its old places, so no other code changes. The switch runs before the program reads a voice.
- A power cut at any step ends in a whole set (test: each rename, replace, remove and sync cut one time).
- Set members are checked by name, type and size, and the settings by the same rules as `PUT /config`. Paths inside a
  set are ignored. The verifier is a pickle file, as before: the trust is the same as for the adoption bundle.
- The first start with this code says "the set here was made with the microphone plugged in now". On 28/12 the owner
  changed the two boards, so both satellites need the state file before the update (release notes, House side).

Rejected: profiles per microphone on the VM only (the verifier and the threshold live on the Pi); asking for a new
voice learning at each change (the owner asked for a change with the power on).

## 6. Not in this change

- The low voltage itself. It is the supply, the cable or the plug.
- Profile growth per microphone on the VM.
