#!/usr/bin/env bash
# Tests ota/self_update.sh with stub trees, a stub systemctl and a local HTTP server that answers like the agent.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
T=$(mktemp -d); trap 'kill $SRV 2>/dev/null || true; rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/new/agents/server" "$T/old/agents/server"
printf '#!/bin/sh\nexit 0\n' > "$T/bin/systemctl"; chmod +x "$T/bin/systemctl"
for v in new old; do
  printf '#!/bin/sh\necho "$FRIDAY_VERSION_LINE" > %s/installed\n' "$T" > "$T/$v/agents/server/install.sh"
done
export PATH="$T/bin:$PATH" FRIDAY_SELF_STABLE=1 FRIDAY_AGENT_DIR="$T/agent"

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

# 4) the libraries of before come back from a copy, so the way back asks nothing of the network; the copy is not kept
agent() { rm -rf "$T/agent"; mkdir -p "$T/agent/venv/lib"; echo "old library" > "$T/agent/venv/lib/x"; }
printf '#!/bin/sh\necho "new library" > %s/agent/venv/lib/x; echo more > %s/agent/venv/lib/y\nexit ${PIP_FAILS:-0}\n' "$T" "$T" \
  > "$T/new/agents/server/install.sh"
printf '#!/bin/sh\ncp -r %s/agent/venv/lib %s/found\n' "$T" "$T" > "$T/old/agents/server/install.sh"
for fails in 0 1; do
  agent; rm -rf "$T/found"
  PIP_FAILS=$fails FRIDAY_SELF_URL=http://127.0.0.1:9/x bash "$HERE/self_update.sh" "$T/new" "v0.3.0 b" "$T/old" "v0.3.0 b" \
    "$T/r.json" 1 && { echo "FAIL: exit 0 on a failed renewal"; exit 1; } || true
  [ "$(cat "$T/found/"*)" = "old library" ] || { echo "FAIL: the old tree found $(cat "$T/found/"*)"; exit 1; }
  [ "$(ls "$T/agent")" = venv ] || { echo "FAIL: left behind: $(ls "$T/agent")"; exit 1; }
done
# 5) the good path: with or without space for the copy the new libraries stay, and nothing is left behind
for free in 99999999 1000; do
  agent
  printf '#!/bin/sh\necho head; echo "disk 1 1 %s 1%% /"\n' "$free" > "$T/bin/df"; chmod +x "$T/bin/df"
  FRIDAY_SELF_URL=http://127.0.0.1:$PORT/v1/ota/offer bash "$HERE/self_update.sh" "$T/new" "v0.3.0 b" "$T/old" "v0.3.0 b" \
    "$T/r.json" 10
  grep -q '"result": "installed"' "$T/r.json" || { echo "FAIL: $(cat "$T/r.json")"; exit 1; }
  [ "$(cat "$T/agent/venv/lib/x")" = "new library" ] && [ "$(ls "$T/agent")" = venv ] \
    || { echo "FAIL: the new libraries are not alone: $(ls "$T/agent")"; exit 1; }
done
echo "self_update: ok"
