"""Create a standalone paper from the bundled, precompiled review."""
from pathlib import Path

from . import PACKAGE_ROOT, UsageError, load_json, macros, record, setup, storage

SAMPLE = PACKAGE_ROOT / "sample"


def create(paper: Path) -> None:
    if paper.exists() or paper.is_symlink():
        raise UsageError(f"{paper} already exists. Choose a new folder with --paper, or reopen with papertracked desk.")
    if any((p / ".papertracked" / "paper.json").is_file() for p in paper.resolve().parents):
        raise UsageError("Choose an example folder outside your existing paper.")
    source = (SAMPLE / "main.tex").read_bytes()
    history = load_json(SAMPLE / "history.json", "example history")
    if history["source"] != macros.digest(source) or history["macros"] != macros.digest(macros.SHIPPED.read_bytes()):
        raise UsageError("The example does not match this installation. Reinstall PaperTracked.")
    first, second = (e for e in history["events"] if e["event"] == "version")
    versions = ((first, (SAMPLE / "v1.pdf").read_bytes()), (second, (SAMPLE / "v2.pdf").read_bytes()))
    for event, data in versions:
        if event["pdf_sha256"] != macros.digest(data):
            raise UsageError("The example PDF is damaged. Reinstall PaperTracked.")
    paper.mkdir(mode=0o700)
    (paper / "main.tex").write_bytes(source)
    setup.setup(paper, "heat", "main.tex", "latexmk -pdf", False, desk="local")
    for event, data in versions:
        storage.keep_pdf(paper, event["pdf_sha256"], data)
    (paper / "main.pdf").write_bytes(versions[-1][1])
    # This is one import. Line order keeps the versions and edits together
    # even when several writes would fall in the same clock tick.
    record.write_op(paper, "example", "example", history["events"])
