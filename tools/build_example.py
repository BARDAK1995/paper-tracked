"""Build the small, precompiled example shipped in the Python distribution.

Maintainer tool. Run in the source tree with an unused output directory.
The installed application never launches a TeX process.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from papertracked import apply, macros, record, setup, version  # noqa: E402

EDITS = [
    {"file": "main.tex", "old": "heat passes", "new": "heat per second passes",
     "note": None, "origin": "author", "why": "A steady balance compares rates of heat flow."},
    {"file": "main.tex", "old": "the average of the two end\ntemperatures", "new": "50 degrees Celsius",
     "note": None, "origin": "author", "why": "Give the predicted thermometer reading explicitly."},
]


def compile_pdf(paper: Path, output: Path) -> None:
    env = dict(os.environ, SOURCE_DATE_EPOCH="1797724800", FORCE_SOURCE_DATE="1")
    for _ in range(3):
        subprocess.run(["pdflatex", "-no-shell-escape", "-halt-on-error", "-file-line-error",
                        "-interaction=nonstopmode", "main.tex"], cwd=paper, check=True, env=env,
                       timeout=120, stdin=subprocess.DEVNULL)
    built = version.version(paper, exit_code=0)
    shutil.copyfile(paper / "main.pdf", output / (built["version"] + ".pdf"))


def build(output: Path) -> None:
    if output.exists():
        raise SystemExit("Choose a new output directory.")
    with tempfile.TemporaryDirectory(prefix="papertracked-sample-") as tmp:
        paper = Path(tmp)
        sample = paper / "sample"
        sample.mkdir()
        shutil.copyfile(ROOT / "tools" / "sample.tex", paper / "main.tex")
        setup.setup(paper, "heat", "main.tex", "latexmk -pdf", False, host="codex")
        compile_pdf(paper, sample)
        apply.apply(paper, EDITS)
        compile_pdf(paper, sample)
        shutil.copyfile(paper / "main.tex", sample / "main.tex")
        # Keep the actual build and edit data. Each new example receives its own
        # operation IDs, timestamps, settings and desk identity on creation.
        events = [{k: v for k, v in e.items() if k not in ("op", "date", "by", "key", "tool")}
                  for e in record.read_events(paper)]
        history = {"source": macros.digest((paper / "main.tex").read_bytes()),
                   "macros": macros.digest(macros.SHIPPED.read_bytes()), "events": events}
        (sample / "history.json").write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n",
                                             encoding="utf-8", newline="\n")
        shutil.copytree(sample, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
