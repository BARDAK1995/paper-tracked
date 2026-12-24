#!/usr/bin/env bash
# Builds ./paper from the plugin's example paper, set up and built, with its first version recorded. With an edits
# file as argument, it also applies those edits, builds again and records the second version. A notes file as second
# argument enters the record before the edits, and a replies file as third argument enters it after them, as in a
# round. The run's workspace is the current folder.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
pt() { papertracked --require-api 2 --host claude "$@" > /dev/null; }
build_and_record() {
  local build_status=0 record_status=0
  (cd paper && latexmk -pdf -interaction=nonstopmode main.tex > /dev/null) || build_status=$?
  pt version --paper paper --exit-code "$build_status" || record_status=$?
  if (( build_status != 0 )); then
    return "$build_status"
  fi
  return "$record_status"
}
pt info --home "$PWD/home"
mkdir -p paper
cp "$ROOT/example/main.tex" "$ROOT/example/refs.bib" paper/
pt setup --desk hosted --paper paper --name heat --main main.tex --build "latexmk -pdf" --commit-rounds no
build_and_record
if [ $# -gt 0 ]; then
  [ $# -lt 2 ] || pt intake --paper paper --notes "$2" --by "A. Author"
  pt apply --paper paper --edits "$1"
  [ $# -lt 3 ] || pt intake --paper paper --notes "$2" --replies "$3" --by "A. Author"
  build_and_record
fi
