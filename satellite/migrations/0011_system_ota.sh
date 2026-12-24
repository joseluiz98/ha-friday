#!/usr/bin/env bash
# 0011 (23/12): the System OTA on a satellite in use (spec 2026-12-23 §8.1). The activation that brings it runs with
# the friday-ota-apply already installed, whose table does not know the new files: they are installed here. Also stops
# the timers of apt, so that only the System OTA installs by itself. The image does the same (customize-chroot.sh).
# Idempotent. Runs as root.
set -uo pipefail
R=${FRIDAY_OTA_ROOT:-}
if [ -z "${FRIDAY_RELEASE_DIR:-}" ]; then echo "0011: FRIDAY_RELEASE_DIR not set" >&2; exit 1; fi
S=$FRIDAY_RELEASE_DIR/system
inst() {  # source mode dest
  if [ ! -f "$S/$1" ]; then echo "0011: missing $1 in the release system files" >&2; return 1; fi
  mkdir -p "$(dirname "$R/$3")" && cp "$S/$1" "$R/$3.new" && chmod "$2" "$R/$3.new" && mv -f "$R/$3.new" "$R/$3"
}
inst friday-system-apply 0755 usr/local/sbin/friday-system-apply || exit 1
inst friday-system-recover.service 0644 etc/systemd/system/friday-system-recover.service || exit 1
# the red light when an update leaves the satellite out of work: started by the helper, never enabled
inst friday-error-light 0755 usr/local/sbin/friday-error-light || exit 1
inst friday-error-light.service 0644 etc/systemd/system/friday-error-light.service || exit 1
systemctl daemon-reload || exit 1
systemctl enable friday-system-recover.service || exit 1
for t in apt-daily.timer apt-daily-upgrade.timer; do
  systemctl disable --now "$t" || echo "0011: $t not disabled (absent?)" >&2
done
echo "0011: System OTA helper installed, apt timers off"
