#!/usr/bin/env bash
# The example paper as an author has it, before setup.
set -euo pipefail
CASE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${CLAUDE_PLUGIN_ROOT:-$(cd "$CASE/../.." && pwd)}"
mkdir -p paper
cp "$ROOT/example/main.tex" "$ROOT/example/refs.bib" paper/
