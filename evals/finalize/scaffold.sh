#!/usr/bin/env bash
# The example paper with the three changes of the fixture round applied and built as v2.
set -euo pipefail
CASE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${CLAUDE_PLUGIN_ROOT:-$(cd "$CASE/../.." && pwd)}"
bash "$CASE/../scaffold.sh" "$ROOT/example/fixtures/round1.json"
