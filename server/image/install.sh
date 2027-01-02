#!/usr/bin/env bash
# Installs the container image sources and builds the image (run on the VM as root): every file of server/image, plus
# voice_gateway/requirements.lock and requirements-ota.txt, goes to /opt/friday/image (each swapped atomically),
# FRIDAY_VERSION records the version, and the image is built as friday:<describe> labelled friday.sha and friday.release. It never switches the running container — that restarts the voice.
# The OTA installer switches at a safe moment; by hand, when no conversation is open:
#   echo FRIDAY_IMAGE_TAG=<describe> > /opt/friday/image/.env && cd /opt/friday/image && docker compose up -d --no-build
#   sudo FRIDAY_VERSION_LINE="<describe> <sha>" bash server/image/install.sh      (scripts/deploy.sh sets the line)
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
DEST=${FRIDAY_IMAGE_DIR:-/opt/friday/image}
LINE=${FRIDAY_VERSION_LINE:?FRIDAY_VERSION_LINE missing (use scripts/deploy.sh)}
TAG=${LINE%% *}
SHA=${LINE##* }
mkdir -p "$DEST"
for f in "$HERE"/*; do
  n=$(basename "$f")
  case "$n" in install.sh) continue ;; esac
  [ -f "$f" ] || continue
  cp -p "$f" "$DEST/.$n.new" && mv -f "$DEST/.$n.new" "$DEST/$n"
done
# The voice gateway lock (the Dockerfile's pip constraint file) and the ota pins live in voice_gateway/ (one copy) and
# join the build context here. One of them missing = no build (the venv would float).
for n in requirements.lock requirements-ota.txt; do
  f="$HERE/../../voice_gateway/$n"
  [ -f "$f" ] || { echo "voice_gateway/$n missing from the tree (ota/components.sh container PATHS)" >&2; exit 1; }
  cp -p "$f" "$DEST/.$n.new" && mv -f "$DEST/.$n.new" "$DEST/$n"
done
echo "$LINE" > "$DEST/.FRIDAY_VERSION.new" && mv -f "$DEST/.FRIDAY_VERSION.new" "$DEST/FRIDAY_VERSION"
if [ "${FRIDAY_NO_BUILD:-}" = 1 ]; then echo "image sources $LINE installed in $DEST (build skipped)"; exit 0; fi
docker build -q -t "friday:$TAG" --label "friday.sha=$SHA" --label "friday.release=$TAG" "$DEST" >/dev/null
echo "image sources $LINE installed in $DEST; built friday:$TAG (not switched)"
