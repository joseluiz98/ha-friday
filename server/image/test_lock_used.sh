#!/usr/bin/env bash
# The image installs the voice gateway venv from voice_gateway/requirements.lock (pip -c), so a rebuild cannot float
# google-genai, aiortc, websockets or protobuf. Checks the Dockerfile, install.sh (the build context) and the two lists
# that say what the container component ships (ota/components.sh for deploy.sh and the OTA, ota/release.json).
#   bash server/image/test_lock_used.sh
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$DIR/../.." && pwd)"
LOCK="$ROOT/voice_gateway/requirements.lock"
OTA="$ROOT/voice_gateway/requirements-ota.txt"
falhou=0
ok() { echo "ok   - $1"; }
erro() { echo "FALHA - $1"; falhou=1; }

[ -f "$LOCK" ] && ok "the lock exists" || { erro "voice_gateway/requirements.lock missing"; exit 1; }

# 1. The Dockerfile copies the lock into the context layer and installs with it as a constraint.
grep -Eq '^COPY requirements\.lock ' "$DIR/Dockerfile" && ok "Dockerfile copies requirements.lock" || erro "Dockerfile does not COPY requirements.lock"
copy_line=$(grep -n '^COPY requirements\.lock ' "$DIR/Dockerfile" | head -1 | cut -d: -f1)
pip_line=$(grep -n 'pip install -c' "$DIR/Dockerfile" | head -1 | cut -d: -f1)
{ [ -n "$copy_line" ] && [ -n "$pip_line" ] && [ "$copy_line" -lt "$pip_line" ]; } \
  && ok "the lock is copied before the install" || erro "the lock must be copied before the pip install"

# 2. The ota pins live in requirements-ota.txt, which the image installs; they equal the lock's (the LiveKit turn
#    detector too: voice_gateway/turn_model.py's golden clip is recorded for that exact package).
grep -Eq '^COPY requirements-ota\.txt ' "$DIR/Dockerfile" && grep -Eq 'pip install -c [^ ]*requirements\.lock -r [^ ]*requirements-ota\.txt' "$DIR/Dockerfile" \
  && ok "Dockerfile installs requirements-ota.txt under the lock" || erro "Dockerfile does not install -r requirements-ota.txt under the lock"
for pkg in pipecat-ai livekit-local-inference; do
  dpin=$(sed -nE "s/^$pkg(\[[^]]*\])?==//p" "$OTA")
  lpin=$(sed -n "s/^$pkg==//p" "$LOCK")
  { [ -n "$dpin" ] && [ "$dpin" = "$lpin" ]; } && ok "$pkg pin $dpin equals the lock" || erro "$pkg: ota pin '$dpin' != lock '$lpin'"
done
# livekit-agents is not installed: the adapter uses only the public livekit-local-inference API (numpy is its one dependency).
! grep -q 'livekit-agents' "$DIR/Dockerfile" && ! grep -q '^livekit-agents' "$LOCK" \
  && ok "livekit-agents is not installed" || erro "livekit-agents must not be in the Dockerfile or the lock"

# 3. Every pinned line is exact (no ranges, no extras: a constraints file takes neither).
bad=$(grep -vE '^(#|$)' "$LOCK" | grep -vE '^[A-Za-z0-9._-]+==[0-9][A-Za-z0-9._+!-]*$' | head -3)
[ -z "$bad" ] && ok "the lock is exact pins only" || erro "not an exact pin: $bad"

# 4. install.sh puts the lock in the build context, taken from voice_gateway/ in the tree it runs from, in the layout
#    deploy.sh ships (server/image + the lock only) as well as in the full release tree the OTA extracts.
T="$(mktemp -d "${TMPDIR:-/tmp}/lockused.XXXXXX")"; trap 'rm -rf "$T"' EXIT
mkdir -p "$T/tree/server" "$T/tree/voice_gateway"
cp -a "$DIR" "$T/tree/server/image"
cp "$LOCK" "$OTA" "$T/tree/voice_gateway/"
FRIDAY_NO_BUILD=1 FRIDAY_IMAGE_DIR="$T/dest" FRIDAY_VERSION_LINE="v0.0.0-test 0000000000000000000000000000000000000000" \
  bash "$T/tree/server/image/install.sh" >/dev/null 2>&1
cmp -s "$LOCK" "$T/dest/requirements.lock" && ok "install.sh copies the lock into the context" || erro "install.sh did not put an identical requirements.lock in the context"
cmp -s "$OTA" "$T/dest/requirements-ota.txt" && ok "install.sh copies the ota pins into the context" || erro "install.sh did not copy requirements-ota.txt"
# the labels say which release and commit the image holds (the agent reads them: an image tag may name a system set)
mkdir -p "$T/bin"; printf '#!/bin/sh\necho "$@" > %s/docker.args\n' "$T" > "$T/bin/docker"; chmod +x "$T/bin/docker"
PATH="$T/bin:$PATH" FRIDAY_IMAGE_DIR="$T/dest" FRIDAY_VERSION_LINE="v0.0.0-test 0000000000000000000000000000000000000000" \
  bash "$T/tree/server/image/install.sh" >/dev/null 2>&1
grep -q -- '--label friday.sha=0\{40\} --label friday.release=v0.0.0-test ' "$T/docker.args" \
  && ok "the image is labelled with its release" || erro "no friday.release label: $(cat "$T/docker.args" 2>/dev/null)"
rm -rf "$T/dest" "$T/tree/voice_gateway"
FRIDAY_NO_BUILD=1 FRIDAY_IMAGE_DIR="$T/dest" FRIDAY_VERSION_LINE="v0.0.0-test 0000000000000000000000000000000000000000" \
  bash "$T/tree/server/image/install.sh" >/dev/null 2>&1 \
  && erro "install.sh must refuse when the lock is not in the tree" || ok "install.sh refuses a tree without the lock"

# 5. The container component ships the lock and the ota pins (deploy.sh archives only PATHS; a change must rebuild).
paths=$(cd "$ROOT" && bash -c '. ota/components.sh && friday_component container && echo "$PATHS"')
for f in voice_gateway/requirements.lock voice_gateway/requirements-ota.txt; do
  case " $paths " in *" $f "*) ok "components.sh: container ships $f" ;; *) erro "components.sh container PATHS lacks $f: $paths" ;; esac
  jq -e --arg f "$f" '.components.container | index($f)' "$ROOT/ota/release.json" >/dev/null \
    && ok "release.json: a change of $f touches the container" || erro "ota/release.json container lacks $f"
done

exit "$falhou"
