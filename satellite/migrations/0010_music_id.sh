#!/usr/bin/env bash
# 0010 (21/12): fixes the Sendspin client id of a satellite already in use. Without `id`, the player takes the MAC of
# whichever interface is up each time it connects; MK2 (cable + Wi-Fi) changed it at a reboot and Music Assistant made
# a new player (spec 2026-12-21-satellite-music-identity). The id written is the MAC in use now, so the player stays.
# Also drops the old fixed `name = Escritório`: Home Assistant names the player after the room. Idempotent. Runs as root.
set -uo pipefail
R=${FRIDAY_OTA_ROOT:-}
CONF=$R/etc/sendspin-cli.conf
if [ ! -f "$CONF" ]; then echo "0010: no Sendspin player installed, nothing to do"; exit 0; fi
if grep -Eq '^[[:space:]]*id[[:space:]]*=' "$CONF"; then
  ID_LINE=""
else
  IF=$(ip -o addr show up scope global 2>/dev/null | awk '{print $2}' | sed 's/:$//' | head -n1)
  MAC=$(tr 'A-F' 'a-f' < "$R/sys/class/net/${IF:-none}/address" 2>/dev/null | tr -d '[:space:]')
  case "$MAC" in
    ??:??:??:??:??:??) [ -n "${MAC//[0:]/}" ] || MAC="" ;;  # all zeros is no address
    *) MAC="" ;;
  esac
  if [ -z "${IF:-}" ] || [ -z "$MAC" ]; then echo "0010: no active interface with a MAC; the id was not written" >&2; exit 1; fi
  ID_LINE="id = $MAC"
fi
NEW=$CONF.new
{ grep -vx 'name = Escritório' "$CONF" || true; [ -z "$ID_LINE" ] || printf '%s\n' "$ID_LINE"; } > "$NEW" || { rm -f "$NEW"; exit 1; }
if cmp -s "$NEW" "$CONF"; then rm -f "$NEW"; else chmod 0644 "$NEW" && mv -f "$NEW" "$CONF" || exit 1; fi
if [ -z "$R" ]; then
  systemctl try-restart sendspin-cli >/dev/null 2>&1 || true
fi
echo "0010: Sendspin id fixed${ID_LINE:+ ($ID_LINE)}"
