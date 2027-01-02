#!/usr/bin/env bash
# Puts the server agent back after an update that failed or that a power cut stopped. self_update.sh reads the functions
# from here; friday-agent-heal.service runs the copy in /opt/friday/agent-heal.sh at each boot, before the agent starts.
# A cut can stop this script too, so each step can be done again. The folder names say where the update was:
#   agent.tmp      a copy that is not complete. It counts for nothing.
#   agent.before   the complete agent from before the update: the update did not end, so this one goes back.
#   agent.gone     what nobody needs any more; it is deleted.
# `.update` is in the copy only: the tag, the result file and the unit file of before. It stays until the outcome is
# told, so in `agent` it says "went back, not told yet", and in `agent.gone` "installed, not told yet".
set -uo pipefail
D=${FRIDAY_AGENT_DIR:-/opt/friday/agent}
UNIT=${FRIDAY_UNITS:-/etc/systemd/system}/friday-server-agent.service

# Only the disk of these paths: a `sync` of all disks waits also for a network share that does not answer.
flush() { sync -f "$@"; }

# by renames only: no network, and no moment with half an agent in the place of the agent
put_back() {
  [ -d "$D.before" ] || return 1
  if [ -e "$D" ]; then rm -rf "$D.gone" && mv -T "$D" "$D.gone" || return 1; fi
  mv -T "$D.before" "$D" && unit_back
}

unit_back() {
  local was="$D/.update/friday-server-agent.service"
  if [ -f "$was" ] && ! cmp -s "$was" "$UNIT"; then
    cp "$was" "$UNIT.tmp" && mv -f "$UNIT.tmp" "$UNIT"
    systemctl daemon-reload
  fi
  return 0
}

# tell <result file> <tag> <result> <stage>
tell() {
  printf '{"tag": "%s", "result": "%s", "stage": "%s", "at": %s}\n' "$2" "$3" "$4" "$(date +%s)" > "$1.tmp" \
    && sync "$1.tmp" && mv -f "$1.tmp" "$1"
  flush "$(dirname "$1")" "$D"  # on the disk before the trace of the update goes
}

tell_from() {  # tell_from <.update> <result> <stage>: only with both files, a cut can leave half of it
  [ ! -s "$1/result" ] || [ ! -s "$1/tag" ] || tell "$(cat "$1/result")" "$(cat "$1/tag")" "$2" "$3"
}

clean() { rm -rf "$D/.update" "$D.tmp" "$D.gone/.update" "$D.gone"; }

[ "${BASH_SOURCE[0]}" = "$0" ] || return 0

systemctl is-active -q friday-ota-self && exit 0  # an update is at work now, and it does this itself
put_back
if [ -d "$D/.update" ]; then
  unit_back
  tell_from "$D/.update" rolled_back interrupted
elif [ ! -d "$D.before" ]; then
  tell_from "$D.gone/.update" installed ""
fi
[ -d "$D" ] && clean
exit 0
