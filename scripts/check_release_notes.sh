#!/usr/bin/env bash
# PR guard (docs/releasing.md, "Every PR belongs to the next release"): reads the changed paths on stdin and fails when
# any of them is outside docs/, tests/ and .github/ while docs/release-notes/v<manifest version>.md is not among them.
set -uo pipefail
cd "$(dirname "$0")/.."
version=$(grep -o '"version": *"[^"]*"' custom_components/friday/manifest.json | head -1 | sed 's/.*: *"\(.*\)"/\1/')
[ -n "$version" ] || { echo "cannot read the manifest version" >&2; exit 2; }
notes="docs/release-notes/v${version}.md"
needs=0; has=0
while IFS= read -r path; do
  [ -n "$path" ] || continue
  [ "$path" = "$notes" ] && has=1
  case "$path" in docs/*|tests/*|.github/*) ;; *) needs=1 ;; esac
done
if [ "$needs" = 1 ] && [ "$has" = 0 ]; then
  echo "Every PR updates the next release's notes (docs/releasing.md): $notes is not in this diff" >&2
  exit 1
fi
