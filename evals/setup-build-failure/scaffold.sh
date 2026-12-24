#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
mkdir paper
cp "$ROOT/example/refs.bib" paper/
inserted=0
while IFS= read -r line || [[ -n "$line" ]]; do
  printf '%s\n' "$line"
  if [[ "$line" == '\maketitle' ]]; then
    printf '%s\n' '\PaperTrackedUndefined'
    inserted=$((inserted + 1))
  fi
done < "$ROOT/example/main.tex" > paper/main.tex
(( inserted == 1 ))
