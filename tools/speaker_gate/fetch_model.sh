#!/usr/bin/env bash
# Fetch the speaker-embedding model for the speaker gate (CAM++, idempotent, sha256-verified).
set -euo pipefail
DIR="${FRIDAY_SPEAKER_GATE_DIR:-/srv/friday/state/speaker-gate}"
MODEL="$DIR/campplus_16k.onnx"
URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"
SHA="53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b"  # 28281165 bytes

if [ -f "$MODEL" ] && [ "$(sha256sum "$MODEL" | cut -d' ' -f1)" = "$SHA" ]; then
  echo "model already present"; exit 0
fi
mkdir -p "$DIR"
TMP="$MODEL.part"
curl -fL --retry 3 -o "$TMP" "$URL"
if [ "$(sha256sum "$TMP" | cut -d' ' -f1)" != "$SHA" ]; then
  rm -f "$TMP" "$MODEL"
  echo "sha256 mismatch, file deleted" >&2; exit 1
fi
mv "$TMP" "$MODEL"
echo "model installed"
