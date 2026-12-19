# Owner decisions open after v0.5.0

**Status:** open (owner, 18/12/2026). None of them blocks v0.5.0.
Each item waits for an owner decision. When the owner decides, the item moves to its subject page or to its own evolution document.

## 1. Cost of the night pass of learned voices

The night pass that groups unknown voices ([voice document §4.2](../how-it-works/voice-turns-and-identity.md#42-learned-voices)) is pure Python in the agent process.
Its time grows about as the cube of the number of windows (final review of v0.5.0, 18/12).
With hundreds of windows it can hold the CPU for tens of seconds to minutes during 01:00–05:59. The voice check competes for the same CPU.
Not measured: the CPU run of Task 17 did not include a night pass. There are 0 windows in production today.

Options:

1. Set a maximum number of windows each night.
2. Run the grouping in a separate process.
3. Accept it as it is.

## 2. Labelling page and the shared thread pool

The routes of the labelling page ([voice-clip-labels.md](../how-it-works/voice-clip-labels.md)) scan every source folder and read each WAV header, one time for each request.
They run in the same thread pool as the voice check. A page that asks for many clips at one time can delay the voice check.
The fix is known: a separate pool, as for the profile refine. It was left as is, because only an admin opens the page, and not often.

Options: give the page its own pool, or accept it.

## 3. Music after an alarm ramp, with ducking off

With music ducking on, the satellite sets the music back to 100 % when it stops ([satellite-settings.md](../satellite-settings.md#music-ducking-the-ducking-switch-ducking_level-and-ducking_restore-pi-keys-music_duck_percent-and-music_restore_s)).
With ducking off, an alarm ramp that stops before its end can leave the music low.

Options: set the music back to 100 % also in this case, or keep it as today.

## 4. Stops of the VM host

The host of the VM stopped on 06/12, 10/12 and 17/12 (about 16:15). The cause is not known.

Options: start an investigation (host logs, temperature, power, memory), or wait for the next stop.

## 5. A few seconds after the wake word in the clip context

The context of a clip ([voice-clip-labels.md](../how-it-works/voice-clip-labels.md)) holds the audio before the activation.
It does not hold the request that follows the wake word. Thus "Contexto" does not show what the person asked.

Options: keep a few seconds after the wake word in the context, or keep it as today.
A change keeps more household speech on the satellite and the VM. The owner decides this.

## History

- 18/12: listed after the final review of v0.5.0 and the work of 17/12 and 18/12.
