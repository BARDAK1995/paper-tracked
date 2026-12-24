"""Paper-owned settings and content-addressed PDFs, independent of desk provider."""
import json
import re
from pathlib import Path

from . import UsageError, json_text, local_path, macros, record, write_file

ROOT = Path(".papertracked")
PDFS = ROOT / "pdfs"


def ignore_rules(previous: bytes | None, kind: str) -> bytes:
    data = previous or b""
    rules = [b"work/", b"page.html", b"/pdfs/"]
    if kind == "local":
        rules.append(b"desk/")
    newline = b"\r\n" if b"\r\n" in data else b"\n"
    missing = [rule for rule in rules if rule not in data.splitlines()]
    if not missing:
        return data
    if data and not data.endswith(b"\n"):
        data += newline
    return data + newline.join(missing) + newline


def pdf_path(paper: Path, digest: str) -> Path:
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise UsageError("This version has an invalid PDF digest.")
    return local_path(paper, PDFS / (digest + ".pdf"))


def keep_pdf(paper: Path, digest: str, content: bytes) -> None:
    """A version can only refer to a complete copy with the expected hash."""
    path = pdf_path(paper, digest)
    if macros.digest(content) != digest:
        raise UsageError("The PDF changed. Rebuild the paper or restore the exact recorded PDF.")
    previous = macros.read_copy(paper, path)
    if previous is not None:
        if previous != content:
            raise UsageError("The stored PDF is damaged. Restore the matching PDF before continuing.")
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_file(path, content)


def _ignore(paper: Path, settings: dict) -> None:
    path = local_path(paper, ROOT / ".gitignore")
    previous = macros.read_copy(paper, path)
    wanted = ignore_rules(previous, record.desk_settings(settings)["kind"])
    if wanted != previous:
        write_file(path, wanted, expected=previous)


def _preserve(paper: Path, settings: dict, versions: list[dict]) -> set[str]:
    """Copy matching historic files before the next build can replace the main PDF."""
    have = set()
    missing = set()
    for digest in dict.fromkeys(v["pdf_sha256"] for v in versions):
        target = pdf_path(paper, digest)
        data = macros.read_copy(paper, target)
        if data is None and record.is_local(settings):
            old = local_path(paper, ROOT / "desk" / "pdfs" / target.name)
            data = macros.read_copy(paper, old)
            if data is not None and macros.digest(data) == digest:
                keep_pdf(paper, digest, data)
        if data is None:
            missing.add(digest)
        elif macros.digest(data) != digest:
            raise UsageError(f"The stored PDF for {digest} is damaged. Restore the exact recorded bytes.")
        else:
            have.add(digest)
    if missing:
        main = local_path(paper, Path(settings["main"]).with_suffix(".pdf"))
        data = macros.read_copy(paper, main)
        if data is not None:
            digest = macros.digest(data)
            if digest in missing:
                keep_pdf(paper, digest, data)
                have.add(digest)
    return have


def upgraded_settings(settings: dict) -> bytes:
    upgraded = dict(settings, record_format=record.RECORD_FORMAT, desk=record.desk_settings(settings))
    return (json.dumps(upgraded, ensure_ascii=False, indent=1) + "\n").encode("utf-8")


def prepare(paper: Path) -> dict:
    """Idempotent migration. Publish settings last, after protecting the available PDFs."""
    path = local_path(paper, ROOT / "paper.json")
    before = path.read_bytes()
    settings = record.paper_settings(paper)
    if settings != json.loads(json_text(path, before)):
        raise UsageError("The settings changed. Read the paper again.")
    events = record.raw_events(paper)
    record.check_authority(paper, settings, events)
    versions = [e for e in events if e["event"] == "version"]
    _ignore(paper, settings)
    have = _preserve(paper, settings, versions)
    desk = record.desk_settings(settings)
    if settings["record_format"] != record.RECORD_FORMAT:
        write_file(path, upgraded_settings(settings), expected=before)
    return {"record_format": record.RECORD_FORMAT, "desk": desk,
            "preserved": [v["version"] for v in versions if v["pdf_sha256"] in have],
            "missing": [v["version"] for v in versions if v["pdf_sha256"] not in have]}


def ensure(paper: Path) -> None:
    """Called after validation and before the first durable change, including a source edit."""
    settings = record.paper_settings(paper)
    if settings["record_format"] != record.RECORD_FORMAT:
        prepare(paper)
    else:
        _ignore(paper, settings)
