#!/usr/bin/env bash
# The example paper at v1, and three page notes in ./notes.json. N1 and N2 ask for new wording, and N3 is a question.
set -euo pipefail
CASE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bash "$CASE/../scaffold.sh"
cp "$CASE/notes.json" notes.json
