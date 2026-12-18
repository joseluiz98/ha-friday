"""Builds the golden clip of the turn model test: synthetic, seeded, no recorded voice of anyone.

A voiced, speech-like signal (a harmonic source with a falling pitch, a vowel-like spectral shape and syllable-rate
amplitude bursts) followed by a short tail of faint noise, 16 kHz mono 16-bit. It is not speech, only audio the model
scores deterministically; the test cares that the score stays the same (within 1e-3) for the same package version.

    python3 make_turn_model_golden.py [out.wav]            the committed 2.6 s clip
The timing measurement of the plan uses make_clip(6.0).
"""
import sys
import wave

import numpy as np

RATE = 16000


def make_clip(seconds, seed=20261214, tail_s=0.5):
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    voiced = n - int(tail_s * RATE)
    t = np.arange(n) / RATE
    # falling pitch 150 Hz -> 105 Hz with a slow wobble, like the end of a statement
    f0 = 150.0 - 45.0 * np.clip(t / (voiced / RATE), 0, 1) + 4.0 * np.sin(2 * np.pi * 0.7 * t)
    phase = 2 * np.pi * np.cumsum(f0) / RATE
    sig = np.zeros(n)
    for k in range(1, 30):
        # vowel-like: energy around 700 Hz and 1200 Hz formants
        freq = f0 * k
        gain = np.exp(-((freq - 700) / 350) ** 2) + 0.6 * np.exp(-((freq - 1200) / 450) ** 2) + 0.05
        sig += gain * np.sin(k * phase + rng.uniform(0, 2 * np.pi))
    # syllable bursts at ~4 Hz, the last one decaying
    env = 0.55 + 0.45 * np.sin(2 * np.pi * 4.0 * t - 1.0)
    fade = np.clip((voiced - np.arange(n)) / (0.25 * RATE), 0, 1)
    sig *= env * fade
    sig += 0.02 * rng.standard_normal(n) * (1 + 0.1 * np.sin(2 * np.pi * 3 * t))
    sig += np.where(np.arange(n) >= voiced, 0.003 * rng.standard_normal(n), 0.0)
    sig = 0.5 * sig / np.max(np.abs(sig))
    return np.round(sig * 32767).astype(np.int16)


def write_wav(path, samples):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(samples.tobytes())


if __name__ == "__main__":
    write_wav(sys.argv[1] if len(sys.argv) > 1 else "turn_model_golden.wav", make_clip(2.6))
