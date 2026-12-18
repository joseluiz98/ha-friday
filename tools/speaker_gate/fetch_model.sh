#!/usr/bin/env bash
# Put the speaker gate's ECAPA model (v0.5.0) in place from the vault (idempotent, sha256-checked). Run on the VM as
# root from the repo root; `agents/server/install.sh` does the same on every install. The CAM++ model it replaced is
# kept only in the migration backup (state/speaker-gate-backup-campp-*).
set -euo pipefail
cd "$(dirname "$0")/../.."
DIR="${FRIDAY_SPEAKER_GATE_DIR:-/srv/friday/state/speaker-gate}"
NAME="server/models/ecapa_voxceleb.onnx"
MODEL="$DIR/ecapa_voxceleb.onnx"
SHA=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["files"][sys.argv[2]]["sha256"])' vault/manifest.json "$NAME")
if [ -f "$MODEL" ] && [ "$(sha256sum "$MODEL" | cut -d' ' -f1)" = "$SHA" ]; then
  echo "model already present"; exit 0
fi
mkdir -p "$DIR"
python3 scripts/vault.py fetch "$NAME" "$MODEL"
echo "model installed"
