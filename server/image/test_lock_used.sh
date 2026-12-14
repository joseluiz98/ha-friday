#!/usr/bin/env bash
# The image installs the voice gateway venv from voice_gateway/requirements.lock (pip -c), so a rebuild cannot float
# google-genai, aiortc, websockets or protobuf. Checks the Dockerfile, install.sh (the build context) and the two lists
# that say what the container component ships (ota/components.sh for deploy.sh and the OTA, ota/release.json).
#   bash server/image/test_lock_used.sh
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$DIR/../.." && pwd)"
LOCK="$ROOT/voice_gateway/requirements.lock"
falhou=0
ok() { echo "ok   - $1"; }
erro() { echo "FALHA - $1"; falhou=1; }

[ -f "$LOCK" ] && ok "the lock exists" || { erro "voice_gateway/requirements.lock missing"; exit 1; }

# 1. The Dockerfile copies the lock into the context layer and installs with it as a constraint.
grep -Eq '^COPY requirements\.lock ' "$DIR/Dockerfile" && ok "Dockerfile copies requirements.lock" || erro "Dockerfile does not COPY requirements.lock"
grep -Eq 'pip install -c [^ ]*requirements\.lock .*pipecat-ai\[' "$DIR/Dockerfile" \
  && ok "pipecat installs with -c <lock>" || erro "the pipecat install is not constrained by the lock"
copy_line=$(grep -n '^COPY requirements\.lock ' "$DIR/Dockerfile" | head -1 | cut -d: -f1)
pip_line=$(grep -n 'pip install -c' "$DIR/Dockerfile" | head -1 | cut -d: -f1)
{ [ -n "$copy_line" ] && [ -n "$pip_line" ] && [ "$copy_line" -lt "$pip_line" ]; } \
  && ok "the lock is copied before the install" || erro "the lock must be copied before the pip install"

# 2. The pipecat pin in the Dockerfile equals the lock's.
pin=$(grep -o 'pipecat-ai\[[^]]*\]==[0-9][0-9.]*' "$DIR/Dockerfile" | head -1 | sed 's/.*==//')
locked=$(sed -n 's/^pipecat-ai==//p' "$LOCK")
{ [ -n "$pin" ] && [ "$pin" = "$locked" ]; } && ok "pipecat pin $pin equals the lock" || erro "Dockerfile pin '$pin' != lock '$locked'"

# 2b. The LiveKit turn detector pin in the Dockerfile equals the lock's (voice_gateway/turn_model.py's golden clip is
#     recorded for that exact package).
for pkg in livekit-local-inference; do
  dpin=$(grep -o "\"$pkg==[0-9][0-9.]*\"" "$DIR/Dockerfile" | head -1 | sed 's/.*==//; s/"//')
  lpin=$(sed -n "s/^$pkg==//p" "$LOCK")
  { [ -n "$dpin" ] && [ "$dpin" = "$lpin" ]; } && ok "$pkg pin $dpin equals the lock" || erro "$pkg: Dockerfile pin '$dpin' != lock '$lpin'"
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
cp "$LOCK" "$T/tree/voice_gateway/requirements.lock"
FRIDAY_NO_BUILD=1 FRIDAY_IMAGE_DIR="$T/dest" FRIDAY_VERSION_LINE="v0.0.0-test 0000000000000000000000000000000000000000" \
  bash "$T/tree/server/image/install.sh" >/dev/null 2>&1
cmp -s "$LOCK" "$T/dest/requirements.lock" && ok "install.sh copies the lock into the context" || erro "install.sh did not put an identical requirements.lock in the context"
rm -rf "$T/dest" "$T/tree/voice_gateway"
FRIDAY_NO_BUILD=1 FRIDAY_IMAGE_DIR="$T/dest" FRIDAY_VERSION_LINE="v0.0.0-test 0000000000000000000000000000000000000000" \
  bash "$T/tree/server/image/install.sh" >/dev/null 2>&1 \
  && erro "install.sh must refuse when the lock is not in the tree" || ok "install.sh refuses a tree without the lock"

# 5. The container component ships the lock (deploy.sh archives only PATHS; a lock change must rebuild the image).
paths=$(cd "$ROOT" && bash -c '. ota/components.sh && friday_component container && echo "$PATHS"')
case " $paths " in *" voice_gateway/requirements.lock "*) ok "components.sh: container ships the lock" ;; *) erro "components.sh container PATHS lacks the lock: $paths" ;; esac
jq -e '.components.container | index("voice_gateway/requirements.lock")' "$ROOT/ota/release.json" >/dev/null \
  && ok "release.json: a lock change touches the container" || erro "ota/release.json container lacks the lock"

exit "$falhou"
