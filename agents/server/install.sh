#!/usr/bin/env bash
# Run on the VM as root, from the repo's agents/ parent (e.g. ~/ha-friday): sudo bash agents/server/install.sh
set -euo pipefail
cd "$(dirname "$0")/.."
D=${FRIDAY_AGENT_DIR:-/opt/friday/agent}
S=${FRIDAY_SECRETS_DIR:-/srv/friday/secrets}
# by hand, after an update that was killed: first its way back, or the next boot would do it over this install
[ ! -f "$D-heal.sh" ] || bash "$D-heal.sh"  # does nothing while self_update.sh runs this
mkdir -p "$D" "$S"
python3 -c "import ensurepip" 2>/dev/null || apt-get install -y -qq python3-venv
[ -x "$D/venv/bin/pip" ] || python3 -m venv --clear "$D/venv"
rm -f "$D/friday_agent_core/INSTALLED_LOCK"  # a failed or cut pip leaves no claim about what the venv has
"$D/venv/bin/pip" install -q -r server/requirements.lock
rm -rf "$D/friday_server_agent" "$D/friday_agent_core"
cp -r server/friday_server_agent common/friday_agent_core "$D/"
find "$D" -name __pycache__ -prune -exec rm -rf {} +
# the vault tool and manifest (the satellite update bundle reads them) and the installed version
cp ../scripts/vault.py "$D/vault.py"; cp ../vault/manifest.json "$D/vault-manifest.json"
echo "${FRIDAY_VERSION_LINE:?FRIDAY_VERSION_LINE missing (use scripts/deploy.sh)}" > "$D/friday_agent_core/FRIDAY_VERSION"
cp server/requirements.lock "$D/friday_agent_core/INSTALLED_LOCK"  # the libraries it has now (the way back of a set)
T=$S/agent_token
if [ ! -s "$T" ]; then
  umask 077
  "$D/venv/bin/python" -c "import secrets;print(secrets.token_urlsafe(32))" > "$T"
fi
chmod 600 "$T"
# speaker gate model (v0.5.0, ECAPA) from the vault; without it the gate keeps CAM++ (the migration checks the hash)
SG=${FRIDAY_SPEAKER_GATE_DIR:-/srv/friday/state/speaker-gate}
ECAPA_SHA=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["files"]["server/models/ecapa_voxceleb.onnx"]["sha256"])' ../vault/manifest.json)
if [ "$(sha256sum "$SG/ecapa_voxceleb.onnx" 2>/dev/null | cut -d' ' -f1)" != "$ECAPA_SHA" ]; then
  mkdir -p "$SG"
  python3 ../scripts/vault.py fetch server/models/ecapa_voxceleb.onnx "$SG/ecapa_voxceleb.onnx" \
    || echo "install: ECAPA model not fetched from the vault; the speaker gate keeps CAM++" >&2
fi
cp server/friday-server-agent.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable friday-server-agent
systemctl restart friday-server-agent
