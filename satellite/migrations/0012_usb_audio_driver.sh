#!/usr/bin/env bash
# 0012 (29/12): the USB driver of the Pi 3 (dwc_otg) stops using its shortcut for high-speed audio (bit 2 of
# fiq_fsm_mask, default 0xF). With it, opening one audio stream of the XVF3800 while the other runs can freeze the
# capture at ~1/5 of real time until the Pi restarts (reproduced on 29/12: 1 in 3 and 1 in 11 openings; 0 in 112 without
# it). The Jabra is a full-speed device: another bit serves it, and this one stays as it was.
# Written to the boot partition, so it works from the next restart of the Pi. Harmless after a rollback.
# The image does the same (customize-chroot.sh). Idempotent. Runs as root.
set -uo pipefail
R=${FRIDAY_OTA_ROOT:-}
F=$R/boot/firmware/cmdline.txt
OPT="dwc_otg.fiq_fsm_mask=0xB"
if [ ! -f "$F" ]; then echo "0012: no $F, nothing changed" >&2; exit 0; fi
if grep -q "dwc_otg\.fiq_fsm_mask=" "$F"; then echo "0012: already set"; exit 0; fi
# the kernel reads one line only: a file of another shape is left alone, because a wrong one does not boot
LINE=$(grep -v '^[[:space:]]*$' "$F")
if [ "$(printf '%s\n' "$LINE" | wc -l)" != 1 ] || ! printf '%s' "$LINE" | grep -q "root="; then
  echo "0012: $F has an unknown shape, nothing changed" >&2; exit 0
fi
[ -f "$F.friday.bak" ] || cp "$F" "$F.friday.bak" || exit 1
printf '%s %s\n' "${LINE%"${LINE##*[![:space:]]}"}" "$OPT" > "$F.new" && sync "$F.new" || { rm -f "$F.new"; exit 1; }
grep -q "root=.* $OPT\$" "$F.new" || { rm -f "$F.new"; echo "0012: the new file is wrong, nothing changed" >&2; exit 1; }
mv -f "$F.new" "$F" && sync "$(dirname "$F")" || exit 1
echo "0012: $OPT set, in use from the next restart"
