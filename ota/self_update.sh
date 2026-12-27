#!/usr/bin/env bash
# Replaces the VM agent from outside it (spec 2026-11-10 §13): the agent starts this detached with
#   systemd-run --unit friday-ota-self --collect bash ota/self_update.sh <new_tree> <new_line> <old_tree> <old_line> \
#     <result_file> <timeout_s>
# It installs the new tree (which restarts friday-server-agent), waits until the agent answers on :8801 (the OTA route
# answers 401 without a token), and puts the old agent back when it does not. That is a whole copy of the agent folder
# from before (code, libraries, unit file), so the way back works with no network and after a power cut: agent_heal.sh
# says how, and does it at the next boot. The outcome goes to <result_file> as JSON for whichever agent comes up; nothing
# here prints a secret.
set -uo pipefail
NEW=$1 NEW_LINE=$2 OLD=$3 OLD_LINE=$4 RESULT=$5 TIMEOUT=${6:-180}
URL=${FRIDAY_SELF_URL:-http://127.0.0.1:8801/v1/ota/offer}
TAG=${NEW_LINE%% *}
. "$(dirname "$0")/agent_heal.sh"  # D, UNIT, flush, put_back, tell, clean

# With no space for it (or no agent yet) the update goes on without the copy, and its way back is the old tree and pip.
keep_copy() {
  local kb free
  cp "$NEW/ota/agent_heal.sh" "$D-heal.sh" && cp "$NEW/ota/friday-agent-heal.service" "$(dirname "$UNIT")/" \
    && systemctl daemon-reload && systemctl enable -q friday-agent-heal
  kb=$(du -sk "$D" 2>/dev/null | cut -f1); free=$(df -Pk "$D" 2>/dev/null | awk 'NR==2 {print $4}')
  [ "${free:-0}" -gt $((${kb:-0} + 1048576)) ] && cp -a "$D" "$D.tmp" && mkdir "$D.tmp/.update" \
    && echo "$TAG" > "$D.tmp/.update/tag" && echo "$RESULT" > "$D.tmp/.update/result" || return 1
  cp "$UNIT" "$D.tmp/.update/" 2>/dev/null
  flush "$D"
  mv -T "$D.tmp" "$D.before" && flush "$D"  # under this name it is always complete
}

install_tree() { (cd "$1" && FRIDAY_VERSION_LINE="$2" bash agents/server/install.sh); }

answers() {
  python3 - "$URL" <<'PY'
import sys, urllib.error, urllib.request
try:
    urllib.request.urlopen(sys.argv[1], timeout=5)
    sys.exit(1)  # 200 without a token is not our agent
except urllib.error.HTTPError as e:
    sys.exit(0 if e.code == 401 else 1)
except Exception:
    sys.exit(1)
PY
}

up() { systemctl is-active -q friday-server-agent && answers; }

# up, and still up STABLE seconds later (an agent that crashes right after its first answer is not healthy)
healthy() {
  local end=$((SECONDS + TIMEOUT))
  while [ "$SECONDS" -lt "$end" ]; do
    if up; then sleep "${FRIDAY_SELF_STABLE:-20}"; up && return 0; fi
    sleep 5
  done
  return 1
}

# back <stage>: the way back, which nobody stops
back() {
  trap '' TERM
  if put_back; then systemctl restart friday-server-agent; tell "$RESULT" "$TAG" rolled_back "$1"
  elif install_tree "$OLD" "$OLD_LINE"; then tell "$RESULT" "$TAG" rolled_back "$1"
  else tell "$RESULT" "$TAG" failed rollback; fi
  clean
  exit 1
}

put_back  # of an update that somebody killed: that copy is the good one, and the agent told already that no result came
clean
keep_copy || rm -rf "$D.tmp"
trap 'back interrupted' TERM  # systemd stops this unit: at a shutdown, or when a step used all the memory
install_tree "$NEW" "$NEW_LINE" || back install
healthy || back health
trap '' TERM
flush "$D"
if [ -d "$D.before" ]; then  # from the rename on a boot keeps the new agent; without it a boot would undo the update
  rm -rf "$D.gone" && mv -T "$D.before" "$D.gone" || back health
fi
tell "$RESULT" "$TAG" installed ""
clean
