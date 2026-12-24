"""Record a built PDF as a version, after checking that its tags have settled.

PaperTracked runs no build. The paper's own build command builds it, and this
step reads the result. It refuses a PDF that is older than the source, and a
log that says the tag positions may have moved, because the tags of that PDF
can stand at the wrong lines.
"""
import re
from dataclasses import dataclass
from pathlib import Path

from . import UsageError, local_path
from . import decide, macros, record, storage, tex

WARNING = "Package tracked Warning: Change tags may have moved."
OUTPUT = re.compile(r"^Output written on\s+(.+?)\s*\((\d+)\s+pages?\b", re.M | re.S)
# A LaTeX error starts its line with "! ", or with "file.ext:line: " when the build uses -file-line-error.
ERROR = re.compile(r"^(?:! |(?!\s).+?\.[A-Za-z]+:\d+: (?!(?:(?:LaTeX(?: Font)?|Package \S+|Class \S+) )?(?:Warning|Info): ))")


BOX = re.compile(r"^(?:Over|Under)full \\[hv]box\b")
FONT = re.compile(r"^(?:\[\]\s*)?\\[^\s/]+/(?:[^\s/]+/){3}[^\s/]+\s")


def _errors(text: str) -> list[str]:
    """TeX echoes glyphs after a box diagnostic, sometimes including a literal file:line."""
    result = []
    previous = ""
    for line in text.splitlines():
        if ERROR.match(line) and not (BOX.match(previous) and FONT.match(line)):
            result.append(line)
        previous = line
    return result


@dataclass(frozen=True)
class Build:
    pages: int
    pdf: bytes


def _assess(files: macros.Macros, exit_code: int, events: list[dict]) -> Build:
    """Check the host's build without publishing it or changing the paper."""
    record.require_consistent(events)
    paper = files.paper
    pdf = local_path(paper, files.main.with_suffix(".pdf").relative_to(paper))
    log = local_path(paper, files.main.with_suffix(".log").relative_to(paper))
    raw = log.read_bytes() if log.is_file() else b""
    text = raw.decode("utf-8", errors="replace")
    errors = _errors(text)
    if exit_code != 0 or errors:
        reason = f"The build exited with status {exit_code}." if exit_code else "The build has LaTeX errors."
        raise UsageError("\n".join([reason, *errors]))
    if not pdf.is_file() or not log.is_file():
        raise UsageError(f"{pdf.name} or {log.name} is missing beside {files.main.name}. "
                         "The build must write the PDF and the log into the folder of the main file.")
    sources = [*tex.source_files(paper), files.path]
    newest = max(p.stat().st_mtime_ns for p in sources)
    for output in (pdf, log):
        if output.stat().st_mtime_ns < newest:
            raise UsageError(f"{output.name} is older than the source or tracked.sty. Run the build command again.")
    if WARNING in text:
        raise UsageError("The change tags have not settled, so some tags may stand at the wrong line. "
                         "Run the build command again until the log has no tracked warning. "
                         "When the build then runs nothing, force one run, for latexmk with -g.")
    match = OUTPUT.search(text)
    if not match:
        raise UsageError(f"{log.name} does not say that a PDF was written.")
    name = "".join(match[1].splitlines()).strip('"')
    # With a separate PDF converter TeX reports its own intermediate output.
    job = Path(name)
    if job.stem != pdf.stem or job.suffix not in {".pdf", ".xdv", ".dvi"} or int(match[2]) < 1:
        raise UsageError(f"{log.name} does not report a completed {pdf.name} with at least one page.")
    content = pdf.read_bytes()
    if not content.startswith(b"%PDF-"):
        raise UsageError(f"{pdf.name} does not start with a PDF header.")
    return Build(int(match[2]), content)


def version(paper: Path, *, exit_code: int) -> dict:
    """Validate and record the build before the host offers a single paper commit."""
    files = macros.Macros(paper)
    files.require_current()
    events = record.read_events(paper)
    checked = _assess(files, exit_code, events)
    problems = decide.tag_problems(paper, events, tex.source_files(paper), tex.require_unique_ids(paper))
    if problems:
        raise UsageError("\n".join(problems))
    digest = macros.digest(checked.pdf)
    versions = [e for e in events if e.get("event") == "version"]
    storage.ensure(paper)
    storage.keep_pdf(paper, digest, checked.pdf)
    if record.read_events(paper) != events:
        raise UsageError("The record changed during the build. Check the paper before recording a version.")
    if not record.build_status(events)["needs_build"]:
        last = versions[-1]
        if last["pdf_sha256"] == digest and last["pages"] == checked.pages:
            return {"version": last["version"], "pages": last["pages"], "errors": []}
    numbers = [int(e["version"][1:]) for e in versions if re.fullmatch(r"v[0-9]+", str(e.get("version")))]
    number = max([record.reserved(events, "v"), *numbers]) + 1
    event = {"event": "version", "version": f"v{number}", "commit": None,
             "pdf_sha256": digest, "pages": checked.pages}
    record.write_op(paper, "version", "agent", [event])
    return {"version": event["version"], "pages": event["pages"], "errors": []}


def finish_upgrade(paper: Path, exit_code: int) -> dict:
    """Accept only a clean rebuild with the new macros. No version is recorded here."""
    files = macros.Macros(paper)
    _, before = files.recovery()
    if macros.read_copy(paper, files.path) != files.current:
        raise UsageError(f"tracked.sty changed during the upgrade. Review {files.backup} before continuing.")
    try:
        _assess(files, exit_code, record.read_events(paper))
        after = files.outputs()
        if any(after.get(suffix) == stamp for suffix, stamp in before.items()):
            raise UsageError("The PDF or log still predates this upgrade. Rebuild both files with the new macros.")
    except (UsageError, OSError) as error:
        files.cancel()
        raise UsageError(f"{error}\nRestored the original tracked.sty. Resolve the build problem before upgrading.") from None
    if macros.read_copy(paper, files.path) != files.current:
        raise UsageError(f"tracked.sty changed during the build check. The original remains in {files.backup}.")
    storage.ensure(paper)
    files.backup.unlink()
    return files.status()
