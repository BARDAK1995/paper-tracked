#!/usr/bin/env bash
# Builds ./paper from the plugin's example paper, set up and built, with its first version recorded. With an edits
# file as argument, it also applies those edits, builds again and records the second version. A notes file as second
# argument enters the record before the edits, and a replies file as third argument enters it after them, as in a
# round. The run's workspace is the current folder.
set -euo pipefail
ROOT="${CLAUDE_PLUGIN_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
PY=""
for candidate in python3 python; do
  if "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 10))' > /dev/null 2>&1; then PY="$candidate"; break; fi
done
[ -n "$PY" ] || { echo "No Python 3.10 or newer found." >&2; exit 1; }
pt() { "$PY" "$ROOT/scripts/pt.py" "$@" > /dev/null; }
build() { (cd paper && latexmk -pdf -interaction=nonstopmode main.tex > /dev/null 2>&1); }
mkdir -p paper
cp "$ROOT/example/main.tex" "$ROOT/example/refs.bib" paper/
pt setup --paper paper --name heat --main main.tex --build "latexmk -pdf" --commit-rounds no
build
pt version --paper paper
if [ $# -gt 0 ]; then
  [ $# -lt 2 ] || pt intake --paper paper --notes "$2" --by "A. Author"
  pt apply --paper paper --edits "$1"
  [ $# -lt 3 ] || pt intake --paper paper --notes "$2" --replies "$3" --by "A. Author"
  build
  pt version --paper paper
fi
