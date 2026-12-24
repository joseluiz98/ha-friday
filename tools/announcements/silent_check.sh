#!/usr/bin/env bash
# Silent end-to-end check of announcements in sync, on the real machines (see README.md).
#   FRIDAY_TEST_VM=user@vm SATELLITES="user@satellite-a user@satellite-b" tools/announcements/silent_check.sh [null]
# The output of the players is always `null`: this check makes no sound, and it refuses every other output.
set -uo pipefail
OUTPUT=${1-null}
if [ "$#" -gt 1 ] || [ "$OUTPUT" != null ]; then
  echo "refused: this check is silent, the only output it accepts is 'null'" >&2
  exit 2
fi
: "${FRIDAY_TEST_VM:?set FRIDAY_TEST_VM=user@host}"
: "${SATELLITES:?set SATELLITES=\"user@host user@host\"}"
read -r SAT_A SAT_B EXTRA <<<"$SATELLITES"
if [ -z "${SAT_B-}" ] || [ -n "${EXTRA-}" ] || [ "$SAT_A" = "$SAT_B" ]; then
  echo "SATELLITES must name two different satellites" >&2
  exit 2
fi
IMAGE=${FRIDAY_TEST_IMAGE:-friday:announce-test}
VAULT=${FRIDAY_VAULT:-/srv/friday/vault}
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=5)
NAME=friday-silent-check-$$
STARTED=$SECONDS
LOCAL= VM_DIR= A_DIR= B_DIR=

# The helper wrote its pid and the pid of each player that it started. A pid is ended only while its command line
# still names our folder, so a number that the system gave to another process is left alone.
clean_satellite() {
  "${SSH[@]}" "$1" "d='$2'
    ours() { grep -qaF \"\$d\" /proc/\$1/cmdline 2>/dev/null; }
    pids=\$(cat \"\$d/pids\" 2>/dev/null)
    for i in 1 2 3 4 5 6; do
      left=; for p in \$pids; do ours \$p && left=1; done
      [ -z \"\$left\" ] && break; sleep 0.5
    done
    for p in \$pids; do ours \$p && kill \$p; done
    sleep 0.2
    for p in \$pids; do ours \$p && kill -9 \$p; done
    rm -rf -- \"\$d\""
}

cleanup() {
  status=$?
  trap '' INT TERM HUP
  trap - EXIT
  if [ -n "$A_DIR" ]; then clean_satellite "$SAT_A" "$A_DIR" || echo "cleanup failed, satellite a: $A_DIR" >&2; fi
  if [ -n "$B_DIR" ]; then clean_satellite "$SAT_B" "$B_DIR" || echo "cleanup failed, satellite b: $B_DIR" >&2; fi
  if [ -n "$VM_DIR" ]; then
    "${SSH[@]}" "$FRIDAY_TEST_VM" "for n in $NAME-1 $NAME-2; do sudo docker rm -f \$n >/dev/null 2>&1; done
      rm -rf -- '$VM_DIR'" || echo "cleanup failed on the VM: $VM_DIR" >&2
  fi
  [ -n "$LOCAL" ] && rm -rf -- "$LOCAL"
  echo "run time $((SECONDS - STARTED)) s" >&2
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP

stop() { echo "FAIL setup: $1" >&2; exit 1; }

LOCAL=$(mktemp -d) || stop "no local folder"
SHA=$(python3 -I -c 'import json, sys
print(json.load(open(sys.argv[1]))["files"]["satellite/announce-player/friday-announce-player"]["sha256"])' \
  "$ROOT/vault/manifest.json") || stop "no player in vault/manifest.json"
"${SSH[@]}" "$FRIDAY_TEST_VM" "sudo cat '$VAULT/sha256/$SHA'" >"$LOCAL/friday-announce-player" \
  || stop "the player is not readable in the vault"
echo "$SHA  $LOCAL/friday-announce-player" | sha256sum -c >/dev/null 2>&1 || stop "the player does not match the manifest"

VM_DIR=$("${SSH[@]}" "$FRIDAY_TEST_VM" 'mktemp -d') || stop "no folder on the VM"
A_DIR=$("${SSH[@]}" "$SAT_A" 'mktemp -d') || stop "no folder on satellite a"
B_DIR=$("${SSH[@]}" "$SAT_B" 'mktemp -d') || stop "no folder on satellite b"

mkdir "$LOCAL/vm" "$LOCAL/satellite" \
  && cp "$ROOT/voice_gateway/announce_stream.py" "$HERE/server_side.py" "$LOCAL/vm/" \
  && cp "$ROOT/satellite/program/announce_player.py" "$HERE/satellite_side.py" "$LOCAL/satellite/" \
  && mv "$LOCAL/friday-announce-player" "$LOCAL/satellite/" || stop "the files are not complete"
tar -C "$LOCAL/vm" -cf - . \
  | "${SSH[@]}" "$FRIDAY_TEST_VM" "tar -C '$VM_DIR' -xf - && mkdir -m 700 '$VM_DIR/state'" || stop "copy to the VM"
copy_satellite() { tar -C "$LOCAL/satellite" -cf - . | "${SSH[@]}" "$1" "tar -C '$2' -xf -"; }
copy_satellite "$SAT_A" "$A_DIR" &
copy_a=$!
copy_satellite "$SAT_B" "$B_DIR" &
copy_b=$!
wait "$copy_a" || stop "copy to satellite a"
wait "$copy_b" || stop "copy to satellite b"

python3 -I "$HERE/conductor.py" --output "$OUTPUT" --vm "$FRIDAY_TEST_VM" --vm-dir "$VM_DIR" --image "$IMAGE" \
  --name "$NAME" --satellite "$SAT_A" "$A_DIR" --satellite "$SAT_B" "$B_DIR"
