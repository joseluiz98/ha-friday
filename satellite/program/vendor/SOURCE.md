# vendor/xvf_host.py

- Origin: https://raw.githubusercontent.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/4b49bfd19977c63cf6e90dfe9e5827e74e20bf6d/python_control/xvf_host.py
- Repository: github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY (master at download time)
- Commit: 4b49bfd19977c63cf6e90dfe9e5827e74e20bf6d (committed 2026-09-29)
- Downloaded: 2026-11-05
- Not edited; adapted from outside (see ../ring.py).

Sem licença declarada: uso e backup locais, não versionar em repo público nem republicar.

# vendor/silero_vad_v6.2.onnx

- Origin: https://github.com/snakers4/silero-vad/raw/v6.2/src/silero_vad/data/silero_vad.onnx
- Repository: github.com/snakers4/silero-vad, tag v6.2, file `src/silero_vad/data/silero_vad.onnx` (the tags v6.2.1 to
  v6.2.3 carry the same file; v6.3 is a different model, do not use it here).
- Size 2327524 bytes, sha256 `1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3` (pinned in
  `../end_vad.py`; the program refuses any other file and falls back to openWakeWord's VAD).
- Licence: MIT, Copyright (c) 2020-present Silero Team (see `THIRD_PARTY_NOTICES.md` at the repository root).
- Downloaded: 2026-12-14. Not edited. **Not in git**: the file lives in the vault (`vault/manifest.json`) and ships in
  the satellite image and in the OTA satellite package, to `program/vendor/` next to this file.
- Used by `../end_vad.py` for the end-of-speech probability in the conversations the Pi's speech drives. The wake word
  keeps openWakeWord's own VAD.
