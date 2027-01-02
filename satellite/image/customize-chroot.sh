#!/bin/bash
# Runs INSIDE the arm64 chroot of the base image (as root, under qemu-user-static), called by build.sh.
# Everything it needs is in /payload (copied there by build.sh and removed at the end). Idempotent enough to re-run.
# Nothing from the house goes in: no token, no id, no voice, no recording (spec 2026-11-05 §6.1).
set -euo pipefail
export ORT_DISABLE_TELEMETRY=1   # onnxruntime telemetry: nothing sent and no device id baked into the image
export DEBIAN_FRONTEND=noninteractive
P=/payload
H=/home/jose

echo "== packages (the satellite's common apt items of third_party.json, written by stage.sh as plain names)"
apt-get update -q
PKGS=$(cat $P/apt-packages.txt)   # no python here before apt: stage.sh wrote the list
[ -n "$PKGS" ] || { echo "apt-packages.txt is empty" >&2; exit 1; }
apt-get install -y -q --no-install-recommends $PKGS

echo "== user jose (no password, key only) + sudo + groups"
id jose >/dev/null 2>&1 || useradd -m -s /bin/bash -G audio,plugdev,video,netdev,gpio,i2c,spi jose 2>/dev/null \
  || useradd -m -s /bin/bash jose
usermod -aG audio,plugdev jose
passwd -l jose >/dev/null
install -d -m 0700 -o jose -g jose $H/.ssh
install -m 0600 -o jose -g jose $P/ha_authorized_key.pub $H/.ssh/authorized_keys
install -m 0440 $P/files/etc/sudoers-jose-nopasswd /etc/sudoers.d/010-jose-nopasswd
visudo -cf /etc/sudoers.d/010-jose-nopasswd >/dev/null

echo "== system settings"
install -D -m 0644 $P/files/etc/NM-wifi-powersave.conf /etc/NetworkManager/conf.d/wifi-powersave.conf
install -D -m 0644 $P/files/etc/journald-50-persistente.conf /etc/systemd/journald.conf.d/50-persistente.conf
install -D -m 0644 $P/files/etc/99-respeaker.rules /etc/udev/rules.d/99-respeaker.rules
install -D -m 0644 $P/files/etc/70-jabra-satelite.rules /etc/udev/rules.d/70-jabra-satelite.rules  # hidraw do Jabra para o grupo plugdev (botão, anel)
install -D -m 0644 $P/files/etc/tmpfiles-friday-gravacoes.conf /etc/tmpfiles.d/friday-gravacoes.conf
# one ALSA file per audio board; /etc/asound.conf points to the board in use (Jabra until friday-audio-select runs)
install -d -m 0755 /etc/friday-audio   # readable by the music player (/etc/friday-satelite is 0700)
install -m 0644 $P/asound/jabra.conf /etc/friday-audio/jabra.conf
install -m 0644 $P/asound/xvf3800.conf /etc/friday-audio/xvf3800.conf
ln -sfn /etc/friday-audio/jabra.conf /etc/asound.conf
mkdir -p /var/log/journal

echo "== program, models, sounds"
install -d -o jose -g jose $H/satelite $H/satelite/sons $H/satelite/estado $H/modelos $H/satelite-sync
cp -a $P/modelos/. $H/modelos/
install -d -o jose -g jose -m 0755 /etc/friday-satelite   # firstboot fills it
install -m 0644 $P/house.json /etc/friday-satelite/house.json   # VM address (from the VM local config at build time)

if [ -f $P/release.tar.gz ]; then
  # versioned layout (OTA, spec 2026-11-10 §6.8): the release's own package is the program, the agent and the system
  # files; ~/satelite keeps only data (sons/, estado/), exactly as on a satellite migrated by 0001
  echo "== release (versioned layout)"
  cp -a $P/programa/sons/. $H/satelite/sons/ 2>/dev/null || true   # all the sounds (vault); onboarding comes below too
  TAG=$(python3 -c 'import json,sys,tarfile; print(json.load(tarfile.open(sys.argv[1]).extractfile("manifest.json"))["tag"])' $P/release.tar.gz)
  R=/opt/friday/releases/$TAG
  install -d $R
  tar -xzf $P/release.tar.gz -C $R
  cp -a $R/program/sons/. $H/satelite/sons/ 2>/dev/null || true
  python3 -m venv $R/venv
  # the locks are complete pinned sets; --no-deps as in production (openWakeWord without tflite-runtime)
  $R/venv/bin/pip install --no-cache-dir -q --no-deps -r $R/program/requirements.lock -r $R/agent/requirements.lock
  $R/venv/bin/python -c "import openwakeword.utils as u; u.download_models(['alexa'])" || \
    $R/venv/bin/python -c "import openwakeword.utils as u; u.download_models()"
  touch $R/.complete
  chown -R root:root $R; chmod -R u=rwX,go=rX $R
  ln -sfn releases/$TAG /opt/friday/current
  install -d -m 0755 /var/lib/friday
  install -d -o jose -g jose -m 0755 /var/lib/friday/ota /var/lib/friday/ota/downloads
  # the migrations shipped with this release describe changes this image already has: recorded as done.
  # RULE: a migration that changes system state must also be done here (or in files/) in the same commit,
  # or an image built after it silently skips it (spec §9; the README says so too)
  python3 - $R/migrations $TAG > /var/lib/friday/migrations.json <<'PY'
import json, os, re, sys, time
folder, tag = sys.argv[1], sys.argv[2]
names = sorted(n for n in (os.listdir(folder) if os.path.isdir(folder) else []) if re.match(r"^\d{4}_[a-z0-9_]+\.(sh|py)$", n))
print(json.dumps({n: {"at": time.time(), "tag": tag, "baked": True} for n in names}, indent=1, sort_keys=True))
PY
  bash $R/migrations/0012_usb_audio_driver.sh   # the boot line: the same script as on a satellite in use
  echo "== system files of the release"
  U=$R/system
  visudo -cf $U/sudoers.friday-satellite-agent >/dev/null
  install -m 0440 $U/sudoers.friday-satellite-agent /etc/sudoers.d/friday-satellite-agent
  for h in friday-wifi-apply friday-agent-apply friday-ota-apply friday-system-apply friday-system-python friday-error-light; do install -m 0755 $U/$h /usr/local/sbin/$h; done
  install -d -m 0755 /etc/friday-audio
  install -m 0644 $U/jabra.conf /etc/friday-audio/jabra.conf
  install -m 0644 $U/xvf3800.conf /etc/friday-audio/xvf3800.conf
  ln -sfn /etc/friday-audio/jabra.conf /etc/asound.conf
  install -m 0755 $U/friday-audio-select /usr/local/sbin/friday-audio-select
  install -m 0644 $U/90-friday-audio.rules /etc/udev/rules.d/90-friday-audio.rules
  install -D -m 0644 $U/audio-board.conf /etc/systemd/system/sendspin-cli.service.d/audio-board.conf
  install -m 0644 $U/friday-silence.service /etc/systemd/system/friday-silence.service
  install -m 0755 $U/sync_recordings.sh $H/satelite-sync/sync_recordings.sh
  install -m 0644 $U/friday-system-recover.service /etc/systemd/system/friday-system-recover.service
  systemctl enable friday-system-recover.service
  install -m 0644 $U/friday-error-light.service /etc/systemd/system/friday-error-light.service
else
  # old layout (a manual stage without --package): program in ~/satelite, agent in /opt/friday-satellite-agent
  cp -a $P/programa/. $H/satelite/
  install -d -o jose -g jose $H/satelite/sons/onboarding   # the pre-recorded phrases land here (task 15)
  install -m 0755 $P/sync/sync_recordings.sh $H/satelite-sync/sync_recordings.sh
  install -m 0644 $P/FRIDAY_VERSION $H/satelite/FRIDAY_VERSION

  echo "== agent"
  install -d /opt/friday-satellite-agent
  cp -a $P/agent/friday_satellite_agent $P/agent/friday_agent_core /opt/friday-satellite-agent/
  install -m 0755 $P/agent/friday-wifi-apply /usr/local/sbin/friday-wifi-apply
  install -m 0755 $P/agent/friday-agent-apply /usr/local/sbin/friday-agent-apply
  install -m 0440 $P/agent/sudoers.friday-satellite-agent /etc/sudoers.d/friday-satellite-agent
  visudo -cf /etc/sudoers.d/friday-satellite-agent >/dev/null

  echo "== python venv (the versions of the satellite in production)"
  runuser -u jose -- python3 -m venv $H/oww
  runuser -u jose -- $H/oww/bin/pip install --no-cache-dir -q --upgrade pip
  runuser -u jose -- $H/oww/bin/pip install --no-cache-dir -q --no-deps -r $P/requirements.lock  # lock = pip freeze completo da Pi; o openwakeword de produção foi instalado sem o tflite-runtime (não existe para o Python 3.13)
  # openWakeWord keeps its feature models (melspectrogram, embedding, VAD) outside the wheel
  runuser -u jose -- $H/oww/bin/python -c "import openwakeword.utils as u; u.download_models(['alexa'])" || \
    runuser -u jose -- $H/oww/bin/python -c "import openwakeword.utils as u; u.download_models()"
  U=$P/units
fi

echo "== Sendspin player (optional: only when the tarball was provided)"
if [ -f $P/sendspin/sendspin-cli.tar.gz ]; then
  tar -xzf $P/sendspin/sendspin-cli.tar.gz --strip-components=1 -C / --wildcards '*/usr'
  systemd-sysusers || true
  install -m 0644 $P/sendspin/sendspin-cli.conf /etc/sendspin-cli.conf
  systemctl enable sendspin-cli.service
else
  echo "WARNING: no Sendspin tarball in the payload; the image has no music player (see README)" >&2
fi

echo "== units"
for u in friday-firstboot.service friday-satelite.service friday-satellite-agent.service \
         friday-sync-recordings.service friday-sync-recordings.timer friday-netwatch.service friday-netwatch.timer; do
  install -m 0644 $U/$u /etc/systemd/system/$u
done
systemctl enable ssh.service friday-firstboot.service friday-satelite.service friday-satellite-agent.service \
  friday-sync-recordings.timer friday-netwatch.timer
# only the System OTA installs by itself (spec 2026-12-23 §8.1; migration 0011 does the same on a satellite in use)
systemctl disable apt-daily.timer apt-daily-upgrade.timer

echo "== ownership and cleanup"
chown -R jose:jose $H
rm -f /etc/ssh/ssh_host_*            # regenerated on the first boot of each card
# "uninitialized", as in the official image: an EMPTY file is NOT a first boot (machine-id(5)), and then the host keys
# removed above are never regenerated, sshd does not start and the partition is not expanded (MK2 test, 06/11)
printf 'uninitialized\n' > /etc/machine-id
rm -rf /var/lib/apt/lists/* /root/.cache /tmp/* /payload
apt-get clean
echo "== done"
