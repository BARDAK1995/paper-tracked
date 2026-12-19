"""Shared fixtures of the tests."""
import json
import shutil
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = SCRIPTS.parent
EXAMPLE = REPO / "example"
sys.path.insert(0, str(SCRIPTS))

from ptlib import apply, tex  # noqa: E402

ROUND1 = apply.load_edits(EXAMPLE / "fixtures" / "round1.json")
ORIGINAL = (EXAMPLE / "main.tex").read_text(encoding="utf-8")


def paper_copy(folder: Path) -> Path:
    """A copy of the example paper with the settings that setup writes."""
    folder.mkdir()
    for name in ("main.tex", "refs.bib"):
        shutil.copy(EXAMPLE / name, folder)
    (folder / ".papertracked").mkdir()
    settings = {"record_format": 1, "paper": "heat", "main": "main.tex", "build": "latexmk -pdf"}
    (folder / ".papertracked" / "paper.json").write_text(json.dumps(settings), encoding="utf-8")
    return folder


def without_tags(text: str, keep: str) -> str:
    """The text with every tag replaced by its old text (keep='old') or its new text (keep='new')."""
    for tag in reversed(tex.find_tags(text)):
        text = text[:tag.start] + getattr(tag, keep) + text[tag.end:]
    return text
