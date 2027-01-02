#!/usr/bin/env bash
# The image runs the voice gateway on Python 3.13: the base is Debian trixie (node:24-trixie-slim), and audioop left the
# standard library in 3.13, so the lock pins audioop-lts. Checks the Dockerfile and the lock; the built image is checked by
# the build itself (the RUN that asserts 3.13) and by scripts/test-all.sh.
#   bash server/image/test_python_version.sh
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$DIR/../.." && pwd)"
LOCK="$ROOT/voice_gateway/requirements.lock"
falhou=0
ok() { echo "ok   - $1"; }
erro() { echo "FALHA - $1"; falhou=1; }

{ grep -Fxq 'ARG BASE=node:24-trixie-slim' "$DIR/Dockerfile" && grep -Fxq 'FROM ${BASE}' "$DIR/Dockerfile"; } \
  && ok "Dockerfile base is node:24-trixie-slim" || erro "Dockerfile must have 'ARG BASE=node:24-trixie-slim' and 'FROM \${BASE}'"
grep -qi 'bookworm' "$DIR/Dockerfile" \
  && erro "Dockerfile still mentions bookworm" || ok "Dockerfile has no bookworm"
grep -Fxq 'audioop-lts==0.2.2' "$LOCK" \
  && ok "lock pins audioop-lts==0.2.2" || erro "voice_gateway/requirements.lock must pin audioop-lts==0.2.2"

grep -Fxq 'aiosendspin[server]==14.0.0' "$ROOT/voice_gateway/requirements-ota.txt" \
  && ok "the image installs aiosendspin[server]==14.0.0" || erro "requirements-ota.txt must pin aiosendspin[server]==14.0.0"
for pin in aiosendspin==14.0.0 cpace==0.1.0 mashumaro==3.23 noiseprotocol==0.3.1 zeroconf==0.154.1; do
  grep -Fxq "$pin" "$LOCK" && ok "lock pins $pin" || erro "voice_gateway/requirements.lock must pin $pin"
done

exit "$falhou"
