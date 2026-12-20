"""Record a built PDF as a version, after checking that its tags have settled.

PaperTracked runs no build. The paper's own build command builds it, and this
step reads the result. It refuses a PDF that is older than the source, and a
log that says the tag positions may have moved, because the tags of that PDF
can stand at the wrong lines.
"""
import hashlib
import re
from pathlib import Path

from . import UsageError
from . import record, tex

WARNING = "Package tracked Warning: Change tags may have moved."
OUTPUT = re.compile(r"Output written on\s+.*?\((\d+)\s+pages?", re.S)
# A LaTeX error starts its line with "! ", or with "file.ext:line: " when the build uses -file-line-error.
ERROR = re.compile(r"^(?:! |.*\.[A-Za-z]+:\d+: )")


def version(paper: Path, commit: str | None = None) -> dict:
    settings = record.paper_settings(paper)
    main = paper / settings["main"]
    pdf, log = main.with_suffix(".pdf"), main.with_suffix(".log")
    if not pdf.is_file() or not log.is_file():
        raise UsageError(f"{pdf.name} or {log.name} is missing beside {settings['main']}. Run the build command first.")
    newest = max(p.stat().st_mtime for p in tex.source_files(paper))
    if pdf.stat().st_mtime < newest:
        raise UsageError(f"{pdf.name} is older than the source. Run the build command again.")
    text = log.read_text(encoding="utf-8", errors="replace")
    if WARNING in text:
        raise UsageError("The change tags have not settled, so some tags may stand at the wrong line. "
                         "Run the build command again until the log has no tracked warning. "
                         "When the build then runs nothing, force one run, for latexmk with -g.")
    pages = OUTPUT.search(text)
    if not pages:
        raise UsageError(f"{log.name} does not say that a PDF was written.")
    numbers = [int(e["version"][1:]) for e in record.read_events(paper)
               if e.get("event") == "version" and re.fullmatch(r"v[0-9]+", str(e.get("version")))]
    event = {"event": "version", "version": f"v{max(numbers, default=0) + 1}", "commit": commit,
             "pdf_sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(), "pages": int(pages.group(1))}
    record.write_op(paper, "version", "agent", [event])
    errors = [line for line in text.splitlines() if ERROR.match(line)]
    return {"version": event["version"], "pages": event["pages"], "errors": errors}
