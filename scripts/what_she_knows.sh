#!/usr/bin/env bash
# What the voice and the brain already read about a subject, in production. Read only.
#   scripts/what_she_knows.sh lembr remind        (parts of words, Portuguese and English)
# Run it BEFORE the design of a tool or a text, and again before the PR. Look for three things: a rule that the owner
# taught and the change would lose, a sentence that gives the same job to another path, a routine that uses a tool.
# The output is household data: it never goes to the repo or to a PR.
set -euo pipefail
[ $# -gt 0 ] || { echo "usage: $0 TERM..." >&2; exit 2; }
for t in "$@"; do [[ "$t" =~ ^[[:alnum:]À-ÿ_-]+$ ]] || { echo "a term has only letters, digits, _ and -" >&2; exit 2; }; done
terms=$(IFS='|'; echo "$*")
VM=${FRIDAY_TEST_VM:-$(cat /config/.friday/vm)}
ssh -o BatchMode=yes "$VM" "sudo TERMS='$terms' bash -s" <<'R'
missing=0
W=/srv/friday/home/.openclaw/workspace/friday
O=/srv/friday/state/cataloger/out
show() {
  [ -r "$1" ] || { echo "== $2: NOT READ"; missing=1; return; }
  echo "== $2"; sed 's/", "/",\n"/g' "$1" | grep -niE -- "$TERMS" | cut -c1-900 || true
}
show "$W/AGENTS.md" "facts of the brain (AGENTS.md)"
show "$W/USER.md" "rules the owner taught (USER.md)"
show "$W/MEMORY.md" "memory (MEMORY.md)"
show "$O/voice-directives.md" "rules the voice reads (tonight: a nightly run picks them again, so a rule can be absent tomorrow)"
show "$O/voice-directives-excluded.json" "rules the voice does not read tonight: a voice tool must keep them itself"
show "$O/voice-briefing.md" "house facts the voice reads"
show "$O/brain-capabilities.md" "what the voice reads about the brain"
show /srv/friday/state/skills/skills.json "taught routines (names of tools and steps)"
for f in "$W"/skills/*/SKILL.md; do grep -liE -- "$TERMS" "$f" 2>/dev/null | sed 's/^/== brain skill: /' || true; done
[ $missing = 0 ] || { echo "a file was not read: the answer is not complete" >&2; exit 1; }
R
echo "== texts in this repo"
cd "$(dirname "$0")/.." && git grep -niE -- "$terms" -- 'voice_gateway/*.py' 'brain/skills/*.md' 'server/cataloger/*.md' ':!voice_gateway/test_*' \
  | grep -E '\.md:|["'"'"']' | grep -vE 'logger\.|^[^:]+:[0-9]+:\s*#' | cut -c1-260 || true
