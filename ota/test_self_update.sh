#!/usr/bin/env bash
# Tests ota/self_update.sh with stub trees, a stub systemctl and a local HTTP server that answers like the agent.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
setsid --wait true || { echo "run it in a Debian container on the VM: it needs setsid --wait"; exit 2; }
T=$(mktemp -d) && [ -d "$T" ] || exit 2  # every path below starts with it
trap 'kill $SRV 2>/dev/null || true; rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/new/agents/server" "$T/old/agents/server" "$T/new/ota" "$T/units"
cp "$HERE/agent_heal.sh" "$HERE/friday-agent-heal.service" "$T/new/ota"
printf '#!/bin/sh\nexit 0\n' > "$T/bin/systemctl"; chmod +x "$T/bin/systemctl"
for v in new old; do
  printf '#!/bin/sh\necho "$FRIDAY_VERSION_LINE" > %s/installed\n' "$T" > "$T/$v/agents/server/install.sh"
done
# a `sync` of all disks waits for the network shares of the VM too; and MV_FAILS: the rename that ends a good update
printf '#!/bin/sh\n[ $# -gt 0 ] || echo all >> %s/sync_all\nexec %s "$@"\n' "$T" "$(command -v sync)" > "$T/bin/sync"
printf '#!/bin/sh\ncase "$MV_FAILS $*" in 1*agent.before*agent.gone) exit 1 ;; esac\nexec %s "$@"\n' "$(command -v mv)" > "$T/bin/mv"
chmod +x "$T/bin/sync" "$T/bin/mv"
export PATH="$T/bin:$PATH" FRIDAY_SELF_STABLE=1 FRIDAY_AGENT_DIR="$T/agent" FRIDAY_UNITS="$T/units"

# 1) the agent never answers -> the old tree goes back, result rolled_back/health
FRIDAY_SELF_URL=http://127.0.0.1:9/x bash "$HERE/self_update.sh" "$T/new" "v0.3.0 b" "$T/old" "v0.2.0 a" "$T/r.json" 1 \
  && { echo "FAIL: exit 0 on an unhealthy agent"; exit 1; } || true
grep -q '"result": "rolled_back", "stage": "health"' "$T/r.json" || { echo "FAIL: $(cat "$T/r.json")"; exit 1; }
[ "$(cat "$T/installed")" = "v0.2.0 a" ] || { echo "FAIL: old tree not reinstalled"; exit 1; }

# 2) the agent answers 401 -> installed, the new tree stays
PORT=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')
python3 - "$PORT" <<'PY' &
import http.server, sys
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(401); self.end_headers()
    def log_message(self, *a):
        pass
http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
PY
SRV=$!
sleep 0.5
FRIDAY_SELF_URL=http://127.0.0.1:$PORT/v1/ota/offer bash "$HERE/self_update.sh" "$T/new" "v0.3.0 b" "$T/old" "v0.2.0 a" \
  "$T/r.json" 10
grep -q '"tag": "v0.3.0", "result": "installed"' "$T/r.json" || { echo "FAIL: $(cat "$T/r.json")"; exit 1; }
[ "$(cat "$T/installed")" = "v0.3.0 b" ] || { echo "FAIL: new tree not kept"; exit 1; }
# 3) the libraries of the agent (System OTA): the same release with another lock; an agent that does not answer gets
#    its old libraries back
for v in new old; do
  printf '#!/bin/sh\ncp agents/server/requirements.lock %s/libraries\n' "$T" > "$T/$v/agents/server/install.sh"
  echo "$v libraries" > "$T/$v/agents/server/requirements.lock"
done
FRIDAY_SELF_URL=http://127.0.0.1:9/x bash "$HERE/self_update.sh" "$T/new" "v0.3.0 b" "$T/old" "v0.3.0 b" "$T/r.json" 1 \
  && { echo "FAIL: exit 0 on an unhealthy agent"; exit 1; } || true
grep -q '"result": "rolled_back"' "$T/r.json" || { echo "FAIL: $(cat "$T/r.json")"; exit 1; }
[ "$(cat "$T/libraries")" = "old libraries" ] || { echo "FAIL: old libraries not back"; exit 1; }

# From here on the trees install like the real one: libraries first, then the code and the unit file. `old` cannot install:
# its pip has no network. So each way back below comes from the copy.
kill $SRV; W=$T/w; export FRIDAY_AGENT_DIR=$W/agent FRIDAY_UNITS=$W/units FRIDAY_SELF_STABLE=0
python3 - "$PORT" <<'PY' &
import http.server, sys
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(401); self.end_headers()
    def log_message(self, *a):
        pass
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
PY
SRV=$!
UP=http://127.0.0.1:$PORT/x DOWN=http://127.0.0.1:9/x
cat > "$T/new/agents/server/install.sh" <<'SH'
D=$FRIDAY_AGENT_DIR
rm -f "$D/venv/lib/x"; echo "new library" > "$D/venv/lib/x"; echo more > "$D/venv/lib/y"
[ -z "${PIP_FAILS:-}" ] || exit 1
[ -z "${GONE:-}" ] || { mkdir "$D.gone"; echo x > "$D.gone/x"; }
rm -rf "$D/code"; mkdir "$D/code"; echo new > "$D/code/a"; cp "$D/code/a" "$D/code/b"
echo "new unit" > "$T/unit"; cp "$T/unit" "$FRIDAY_UNITS/friday-server-agent.service"
SH
printf 'exit 1\n' > "$T/old/agents/server/install.sh"
printf '#!/bin/sh\ncase "$*" in *friday-ota-self) exit ${SELF_RUNS:-3} ;; esac\necho "$*" >> %s/systemctl\n' "$T" > "$T/bin/systemctl"
export T
fail() { echo "FAIL: $*: $(ls -A "$W") | $(cat "$W/r.json" 2>/dev/null)"; exit 1; }
fresh() {
  rm -rf "$W"; mkdir -p "$W/agent/venv/lib" "$W/agent/code" "$W/units"
  echo "old library" > "$W/agent/venv/lib/x"; echo old > "$W/agent/code/a"; echo "old unit" > "$W/units/friday-server-agent.service"
}
# update <url> <timeout>: in a process group of its own, as the unit has
update() { setsid --wait bash "$HERE/self_update.sh" "$T/new" "v0.3.0 b" "$T/old" "v0.2.0 a" "$W/r.json" "$2" 2>/dev/null; }
boot() { [ ! -e "$W/agent-heal.sh" ] || setsid --wait bash "$W/agent-heal.sh" 2>/dev/null; }
which_agent() {  # old, new, or what a mix has
  local all; all=$(cd "$W" && find agent -type f | sort | xargs cat; cat "$W/units/friday-server-agent.service")
  case "$all" in $'old\nold library\nold unit') echo old ;; $'new\nnew\nnew library\nmore\nnew unit') echo new ;; *) echo "a mix: $all" ;; esac
}
told() { [ ! -e "$W/r.json" ] || sed 's/.*"result": "\([a-z_]*\)", "stage": "\([a-z]*\)".*/\1 \2/' "$W/r.json"; }
no_rest() { [ "$(cd "$W" && ls -Ad agent* agent/.[a-z]* 2>/dev/null | xargs)" = "agent agent-heal.sh" ]; }

# 4) the way back is whole (libraries, code, unit file) and asks nothing of the network
for pip in "" 1; do
  fresh; PIP_FAILS=$pip FRIDAY_SELF_URL=$DOWN update "" 0 && fail "exit 0 on a failed update"
  [ "$(which_agent)" = old ] && no_rest || fail "not the old agent: $(which_agent)"
  [ "$(told)" = "rolled_back $([ -n "$pip" ] && echo install || echo health)" ] || fail "told"
done
# 5) the good path, with and without space for the copy; with no copy and no network the way back says that it failed
disk() { printf '#!/bin/sh\necho head; echo "disk 1 1 %s 1%% /"\n' "$1" > "$T/bin/df"; chmod +x "$T/bin/df"; }
for free in 99999999 1000; do
  fresh; disk $free; FRIDAY_SELF_URL=$UP update "" 10 || fail "exit 1 on a good update"
  [ "$(which_agent) $(told)" = "new installed " ] && no_rest || fail "the new agent is not alone: $(which_agent)"
done
fresh; FRIDAY_SELF_URL=$DOWN update "" 0 && fail "exit 0 on a failed update"
[ "$(told)" = "failed rollback" ] || fail "a way back that failed was told as good"
disk 99999999

fresh; GONE=1 FRIDAY_SELF_URL=$UP update "" 10 || fail "exit 1 on a good update"
[ "$(which_agent) $(told)" = "new installed " ] && no_rest || fail "an agent.gone was in the way: $(which_agent)"
fresh; MV_FAILS=1 FRIDAY_SELF_URL=$UP update "" 10 && fail "told as installed, and the next boot undoes it"
[ "$(which_agent) $(told)" = "old rolled_back health" ] && no_rest || fail "a rename that failed: $(which_agent)"

# 6) systemd stops the unit (a shutdown, no memory left): the old agent comes back at once
fresh
FRIDAY_SELF_URL=$DOWN setsid bash "$HERE/self_update.sh" "$T/new" "v0.3.0 b" "$T/old" "v0.2.0 a" "$W/r.json" 60 2>/dev/null &
sleep 3; kill -TERM -- -$!; wait $! && fail "exit 0 after a stop"
[ "$(which_agent) $(told)" = "old rolled_back interrupted" ] && no_rest || fail "after a stop: $(which_agent)"

# 7) the power goes away at each command (before it, half done, after it), then the machine starts. And also during
#    that start, one time for each kind of state. `cut` counts the commands and ends the process group at number CUT.
mkdir "$T/cut"
cat > "$T/cut/cut" <<'SH'
#!/bin/bash
name=${0##*/}; real=$(PATH=${PATH#*:} command -v "$name"); [ "$name" != sync ] || real=true
read -r n < "$T/n"; echo $((n + 1)) > "$T/n"
if [ $((n + 1)) = "$CUT" ]; then
  case "$HOW $name" in
    after*) "$real" "$@" ;;
    "half cp") "$real" "$@"; last=${!#}; if [ -d "$last/venv" ]; then rm -rf "$last/venv/lib"; else head -c 200 "$last" > "$T/part"; cat "$T/part" > "$last"; fi ;;
    "half rm") for d in "$@"; do [ ! -d "$d" ] || { find "$d" -type f | head -n 2 | while read -r f; do "$real" -f "$f"; done; break; }; done ;;
  esac
  kill -9 0
fi
exec "$real" "$@"
SH
chmod +x "$T/cut/cut"; for c in mv cp rm mkdir sync systemctl python3; do ln -s cut "$T/cut/$c"; done
with_cut() { echo 0 > "$T/n"; PATH=$T/cut:$PATH CUT=$1 HOW=$2 "${@:3}"; } 2>/dev/null  # not a word about each kill
good_end() {  # the agent is whole, the outcome is the true one, and nothing is left
  local is; is="$(which_agent) $(told)"
  case "$is" in "old "|"old rolled_back interrupted"|"old rolled_back health"|"new installed ") ;; *) fail "$1: $is" ;; esac
  [ ! -e "$W/agent-heal.sh" ] || no_rest || fail "$1: left behind"
}
cuts=0 states=" "
sweep() {  # sweep <start> <url> <timeout>
  local how n m again state
  for how in half after; do
    for ((n = 1; ; n++)); do
      "$1"; FRIDAY_SELF_URL=$2 with_cut $n $how update "" "$3" || true
      [ "$(cat "$T/n")" -ge $n ] || break  # it ended before this cut
      cuts=$((cuts + 1)); state=$(cd "$W" && ls -Ad agent agent.* agent*/.update r.json 2>/dev/null | xargs | tr ' ' ,) || true
      rm -rf "$T/kept"; cp -a "$W" "$T/kept"
      boot; good_end "$1, cut $how $n"
      boot; good_end "$1, cut $how $n, second start"
      case "$states" in *" $state "*) continue ;; esac
      states="$states$state "
      for again in half after; do
        for ((m = 1; ; m++)); do
          rm -rf "$W"; cp -a "$T/kept" "$W"; with_cut $m $again boot || true
          [ "$(cat "$T/n")" -ge $m ] || break
          cuts=$((cuts + 1)); boot; good_end "$1, cut $how $n, and the start cut $again $m"
        done
      done
    done
  done
}
sweep fresh "$DOWN" 0
sweep fresh "$UP" 10
# 8) a second run finds the copy of one that was killed: that copy is the only good agent
killed() { rm -rf "$W"; cp -a "$T/killed" "$W"; }
fresh; FRIDAY_SELF_URL=$UP with_cut 99 after update "" 10; last=$(cat "$T/n")
for ((n = last; n > 0; n--)); do
  fresh; FRIDAY_SELF_URL=$UP with_cut $n after update "" 10 || true
  [ -d "$W/agent.before" ] && [ -e "$W/agent/venv/lib/y" ] && break
done
[ "$n" -gt 0 ] || fail "no run was killed with its copy there"
rm -rf "$T/killed"; cp -a "$W" "$T/killed"
killed; FRIDAY_SELF_URL=$DOWN update "" 0 && fail "exit 0 on a failed update"
[ "$(which_agent) $(told)" = "old rolled_back health" ] && no_rest || fail "the only good copy is gone: $(which_agent)"
killed; FRIDAY_SELF_URL=$UP update "" 10 || fail "exit 1 on a good update"
[ "$(which_agent) $(told)" = "new installed " ] && no_rest || fail "second run: $(which_agent)"
sweep killed "$DOWN" 0
# 9) a start of the unit while an update is at work (`systemctl isolate`) changes nothing
killed; SELF_RUNS=0 boot; [ -d "$W/agent.before" ] || fail "undid an update that is at work"
[ ! -e "$T/sync_all" ] || fail "a sync of all disks"
grep -q '^TimeoutStartSec=[0-9]' "$HERE/friday-agent-heal.service" || fail "the agent waits for the heal unit with no end"
echo "self_update: ok ($cuts cuts)"
