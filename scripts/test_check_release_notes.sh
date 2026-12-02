#!/usr/bin/env bash
# Tests scripts/check_release_notes.sh with fabricated lists of changed paths.
set -uo pipefail
cd "$(dirname "$0")/.."
v=$(grep -o '"version": *"[^"]*"' custom_components/friday/manifest.json | head -1 | sed 's/.*: *"\(.*\)"/\1/')
notes="docs/release-notes/v${v}.md"
fail=0
check() {  # expected_exit, label, paths...
  local want=$1 label=$2; shift 2
  printf '%s\n' "$@" | bash scripts/check_release_notes.sh >/dev/null 2>&1; local got=$?
  [ "$got" = "$want" ] || { echo "FAIL: $label (exit $got, wanted $want)"; fail=1; }
}
check 1 "code change without notes" agents/server/x.py docs/releasing.md
check 0 "code change with notes" agents/server/x.py "$notes"
check 0 "docs, tests and .github only" docs/a.md tests/t.py .github/workflows/tests.yml
check 0 "empty diff"
check 1 "notes of another version do not count" agents/x.py docs/release-notes/v0.0.1.md
out=$(printf 'agents/x.py\n' | bash scripts/check_release_notes.sh 2>&1)
case "$out" in "Every PR updates the next release's notes (docs/releasing.md)"*) ;; *) echo "FAIL: message"; fail=1 ;; esac
# unreadable manifest: exit 2 (fail-safe), tested on a copy of the script in a tree without the manifest
tmp=$(mktemp -d "${TMPDIR:-/tmp}/crn.XXXXXX"); mkdir "$tmp/scripts"; cp scripts/check_release_notes.sh "$tmp/scripts/"
printf 'agents/x.py\n' | bash "$tmp/scripts/check_release_notes.sh" >/dev/null 2>&1; got=$?
rm -rf "$tmp"
[ "$got" = 2 ] || { echo "FAIL: unreadable manifest (exit $got, wanted 2)"; fail=1; }
[ "$fail" = 0 ] && echo "OK"; exit $fail
