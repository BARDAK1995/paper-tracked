#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
bash "$ROOT/evals/setup/scaffold.sh"
pt() { papertracked --require-api 2 --host claude "$@"; }
pt setup --desk hosted --paper paper --name heat --main main.tex \
  --build "latexmk -pdf -interaction=nonstopmode main.tex" --commit-rounds no > /dev/null
cp "$ROOT/scripts/tests/fixtures/tracked-v0.1.3.sty" paper/tracked.sty
status="$(pt status --paper paper)"
[[ "$status" == *'"macros": "legacy"'* ]]
[[ "$status" == *'"sha256": "8c4850b4aa772f5c58da0dec14797fb9c0075ad6a01dda6e4c6c7f85664c2467"'* ]]
[[ "$status" == *'"last_version": null'* ]]
