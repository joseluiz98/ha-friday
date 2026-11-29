# XVF3800 ring volume feedback

Design approved by the owner on 28/11/2026 (in conversation). Calls marked **(builder's call)** were filled in by the designer.
Extends PR #64 (fine volume, 0.4.8). Spec of the parent work: `2026-11-27-fine-volume-design.md`.

## Why
The Jabra ring is driven by the firmware: a volume change lights one LED per step. The XVF3800 ring has no such
behavior, and the program draws nothing when the volume changes (only the `volume_a.wav` beep on voice commands). A change from the app (Home Assistant,
Music Assistant) is silent and dark.

## Goals
- Every volume change asked of the program (voice, "louder/quieter", PUT /config from Home Assistant or Music Assistant)
  shows a temporary bar on the XVF3800 ring: **10 levels**, `LEDs = max(1, ceil(percent / 10))`.
- The bar is computed from the exact percent `ControleVolume` already uses to set the board dB and the `Fine` trim, so
  the LEDs and the sound come from the same number. For the spoken scale (1-10) the bar equals the spoken number:
  the grid percents 9, 18, 27, 36, 45, 55, 64, 73, 82 and 100 give 1 to 10 LEDs.
- Jabra (MK1) behavior is byte-for-byte unchanged.

## Non-goals
- A permanent volume display. A second spoken scale. Feedback for the Jabra physical buttons (the firmware does it).
- Showing the ramp of a rising alarm.

## Anti-goals
- A bar that hides an alarm, an update, an error or setup light, or never goes away.
- A bar that leaves the ring stuck, or a think/DND animation that does not resume afterwards.
- A volume change that fails because the ring failed.

## Approaches
- **A. Temporary bar on the ring (picked by the owner).** Fixed blue, LEDs count the level.
- B. Hardware-step indicator only: repeats the gaps #64 closed.
- C. Color or brightness coding: more calibration, can be confused with listening or thinking.

## Design
- Pure helpers in `ring.py`: `niveis_de_pct(pct)` (1-10) and `quadro_volume(n)` (12 values: LEDs 1..n lit, 0 and 11 dark;
  the arc runs 8 o'clock to 5 o'clock with the gap at the bottom, USB at 12). Raw LED indices, no `LED_OFFSET`, like the mute frame.
- Color: `COR_GIRO_BASE` (blue at the response brightness). Duration `VOLUME_BAR_S` = 1.5 s, renewed by every new change.
- `_Composto.mostrar_volume(pct)` is a no-op (Jabra, NullRing). `Xvf3800Ring.mostrar_volume(pct)` stores the level, arms a timer and
  redraws; `_draw` draws the bar first unless the base is `alarm`, `updating`, `error` or `setup`, or a raw preview is active.
  When the timer ends the base is redrawn, so think/DND animations restart. Nothing is drawn before the first `show`.
- **(builder's call)** The bar draws over the mute indicator for its 1.5 s (the owner adjusting the volume wants to see it); the red mute LEDs return after.
- `ControleVolume(..., ao_mudar=None)` calls `ao_mudar(pct)` at the end of `definir` (so `passo`, voice, PUT /config and the
  MA drag all trigger it), swallowing any exception. The alarm ramp, `entrar_alerta`, `sair_alerta` and `apertou` do not.
  The satellite passes `self._barra_volume`, which calls `self.anel.mostrar_volume(pct)`.

## Rollout and proof
Satellite code only reaches a satellite through a release. MK1 (Jabra) is on alpha and proves non-regression: its ring
does not change. MK2 (XVF3800) is on stable and gets the bar on promotion, after the soak; the gate item for it sits under
"After promotion (stable satellites only)". Until then the proof is the unit tests and the whole-branch review.
