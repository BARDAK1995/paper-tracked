#!/usr/bin/env bash
# The example paper after a first round, built as v2. That round took the notes N1 to N3, answered N1 and N2 with
# the fixture changes and N3 with a reply, and its files are still in the work folder. The open notes of the new
# round, N4 and N5, are questions, in ./notes.json.
set -euo pipefail
CASE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${CLAUDE_PLUGIN_ROOT:-$(cd "$CASE/../.." && pwd)}"
bash "$CASE/../scaffold.sh" "$ROOT/example/fixtures/round1.json" "$CASE/notes1.json" "$CASE/replies1.json"
W=paper/.papertracked/work
mkdir -p "$W"
cp "$CASE/notes1.json" "$W/notes.json"
cp "$ROOT/example/fixtures/round1.json" "$W/edits.json"
cp "$CASE/replies1.json" "$W/replies.json"
cp "$CASE/notes2.json" notes.json
