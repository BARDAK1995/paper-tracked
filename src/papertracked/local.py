"""The local desk shares the paper's immutable record with the command line."""
import errno
import os
import re
import stat
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import UsageError, local_path, macros, page, record, storage

DESK = Path(".papertracked/desk")


class DeskError(UsageError):
    """A fixed message safe to return to the browser without any paper or request data."""


@contextmanager
def exclusive(paper: Path, operation: str):
    """One live desk per paper, and one writer at a time across the desk and CLI.

    The files are inert. Closing the OS handle also releases a lock after a crash.
    """
    folder = DESK if operation == "server" else Path(".papertracked/work")
    path = local_path(paper, folder / (operation + ".lock"))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.exists() and not stat.S_ISREG(path.stat().st_mode):
        raise UsageError("The desk needs regular lock files.")
    with path.open("a+b") as handle:
        if os.fstat(handle.fileno()).st_nlink != 1:
            raise UsageError("The desk lock has other links.")
        deadline = time.monotonic() + 1
        while True:
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as error:
                if error.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise
                if operation == "server":
                    raise DeskError("A local desk is already running for this paper. Stop it before restarting.") from None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise DeskError("Another operation is updating this paper. Retry after it finishes.") from None
                time.sleep(min(0.025, remaining))
        yield


# Send leaves this empty file, and the session that waits for it takes it away.
SENT = Path(".papertracked/work/sent")


def _marker(paper: Path) -> tuple[Path, int | None]:
    path = local_path(paper, SENT)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path, None
    if not stat.S_ISREG(info.st_mode) or info.st_size:
        raise DeskError("Send needs an empty file at .papertracked/work/sent. Check that path first.")
    return path, info.st_mtime_ns


def _text(value, limit=32000) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and bool(value.strip()) and "\x00" not in value


def _validate_mark(mark: dict, pages: int) -> bool:
    if not isinstance(mark, dict) or set(mark) != {"p", "x", "y", "w", "h"}:
        return False
    if type(mark["p"]) is not int or not 1 <= mark["p"] <= pages:
        return False
    for coordinate, size in (("x", "w"), ("y", "h")):
        a, b = mark[coordinate], mark[size]
        if not (type(a) in (int, float) and type(b) in (int, float) and
                -0.01 <= a <= 1 and 0 < b <= 1.02 and a + b <= 1.01):
            return False
    return True


def _validate_action(ident: str, data: dict, snapshot: dict) -> None:
    kind, ref, at = data.get("kind"), data.get("ref"), data.get("at")
    if kind not in page.EVENT_KINDS or kind == "legacy":
        raise DeskError("Unknown author action.")
    if not _text(ref, 96) or not page.EVENT_ID.fullmatch(ref):
        raise DeskError("An action needs a valid note or change ID.")
    if not isinstance(at, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", at):
        raise DeskError("An action needs a UTC time.")
    try:
        datetime.fromisoformat(at[:-1])
    except ValueError:
        raise DeskError("Invalid UTC time.") from None
    actions = snapshot["events"]
    if any(d["ref"] == ref and (d["at"], i) >= (at, ident) for i, d in actions.items()):
        raise DeskError("A newer action exists. Refresh the desk and try again.")
    fields = set(data) - {"kind", "ref", "at"}
    target = ref if kind == "decision" else data.get("version")
    if target in snapshot["meta"]["paper"].get("reserved", []) and "basis" not in fields:
        raise DeskError("This ID was repaired. Refresh the desk before choosing this proposal or PDF.")
    if "basis" in fields:
        fields.remove("basis")
        if kind == "decision":
            expected = snapshot["changes"].get(ref, {}).get("basis")
        elif kind == "note" and ident == ref and _text(data.get("version"), 32):
            expected = snapshot["versions"].get(data["version"], {}).get("pdf_sha256")
        else:
            expected = None
        if not expected or data["basis"] != expected:
            raise DeskError("This action refers to another proposal or PDF. Refresh the desk.")
    if kind == "decision":
        if not (fields == {"decision", "note"} and data["decision"] in page.DECISIONS
                and (data["note"] is None or _text(data["note"]))):
            raise DeskError("Invalid decision fields.")
        if snapshot["changes"].get(ref, {}).get("state") != "undecided":
            raise DeskError("This change is not waiting for a decision.")
        return
    if kind == "note" and ident == ref:
        required = {"text", "quote", "target", "version", "page", "rects", "context_before", "context_after",
                    "reply", "created"}
        if fields != required or data["target"] != "text" or data["reply"] is not None or data["created"] != at:
            raise DeskError("Invalid note fields.")
        if not (_text(data["text"]) and _text(data["quote"]) and _text(data["version"], 32)):
            raise DeskError("A note needs text and a passage from a PDF.")
        if not all(isinstance(data[c], str) and len(data[c]) <= 200 for c in ("context_before", "context_after")):
            raise DeskError("Invalid note context.")
        version = snapshot["versions"].get(data["version"])
        if not version or not version.get("asset"):
            raise DeskError("This PDF is unavailable.")
        rects = data["rects"]
        if not (isinstance(rects, list) and 0 < len(rects) <= 60
                and all(_validate_mark(r, version["pages"]) for r in rects)
                and type(data["page"]) is int and data["page"] == rects[0]["p"]):
            raise DeskError("Invalid marked passage.")
        return
    note = page.view(actions, snapshot["notes"])["notes"].get(ref)
    if not note or note.get("taken"):
        raise DeskError("This note is no longer open.")
    if kind == "note" and (fields != {"text"} or not _text(data["text"])):
        raise DeskError("Only the text of a note may be edited.")
    if kind == "note-deleted" and fields:
        raise DeskError("Deletion takes no extra fields.")


class PaperDesk:
    """A read model of one confirmed version, plus its live author inbox."""

    def __init__(self, paper: Path):
        self.paper = paper
        self.settings = record.paper_settings(paper)
        if not record.is_local(self.settings):
            raise DeskError("This paper uses a hosted desk.")
        self.identity = self.settings["desk"]["id"]
        self._assets = {}

    def _read(self) -> list[dict]:
        current = record.paper_settings(self.paper)
        upgraded = dict(self.settings, record_format=record.RECORD_FORMAT)
        if current != self.settings and current != upgraded:
            raise DeskError("The paper settings changed. Stop this desk and review the settings.")
        self.settings = current
        events = record.read_events(self.paper)
        record.check_authority(self.paper, self.settings, events)
        return events

    def _available(self, digest: str) -> bool:
        path = storage.pdf_path(self.paper, digest)
        try:
            info = path.lstat()
        except FileNotFoundError:
            return False
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise DeskError("Expected a regular PDF with no other links.")
        stamp = (info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)
        if self._assets.get(digest) != stamp:
            if macros.digest(path.read_bytes()) != digest:
                return False
            self._assets[digest] = stamp
        return True

    def snapshot(self, events=None) -> dict:
        events = self._read() if events is None else events
        record.require_consistent(events)
        last = max((i for i, e in enumerate(events) if e.get("event") == "version"), default=-1)
        if last == -1:
            raise DeskError("No recorded PDF yet. Build the paper and record its first version.")
        if any(e["event"] == "resolved" for e in events[last + 1:]):
            raise DeskError("Build and record the repaired paper before continuing on this desk.")
        # A failed build cannot reveal any of its changes or replies to the author.
        collections = {name: {} for name in page.COLLECTIONS}
        visible = events[:last + 1] + [e for e in events[last + 1:] if e["event"] in ("acknowledged", "acted")]
        for path, doc in page._documents(self.settings, visible).items():
            collection, ident = path.split("/", 1)
            if collection == "versions" and self._available(doc["pdf_sha256"]):
                doc["asset"] = doc["pdf_sha256"]
            collections[collection][ident] = doc
        collections["events"] = record.author_events(events)
        return collections

    def pdf(self, version: str) -> bytes:
        events = self._read()
        event = record.latest(events).get((self.settings["paper"] + "/" + version, "version"))
        if not event:
            raise DeskError("Unknown version.")
        digest = event["pdf_sha256"]
        data = macros.read_copy(self.paper, storage.pdf_path(self.paper, digest))
        if data is None or macros.digest(data) != digest:
            raise DeskError("This version's PDF is missing or damaged.")
        return data

    def send(self) -> bool:
        """Ask a waiting session to read the inbox. Leave an untaken request for the next one."""
        with exclusive(self.paper, "record"):
            self._read()
            path, _ = _marker(self.paper)
            path.touch()
        deadline = time.monotonic() + 1.5
        while path.exists():
            if time.monotonic() > deadline:
                return False
            time.sleep(0.05)
        return True

    def _take(self) -> dict | None:
        path, asked = _marker(self.paper)
        if asked is None:
            return None
        history = self._read()
        last = record.latest(history)
        pending = page._pending(self.settings["paper"], history, last, record.author_events(history))
        # The marker and the immutable operation files share the local clock. A browser may not.
        ops = {p.stem for p in record.operation_files(self.paper) if p.stat().st_mtime_ns <= asked}
        covered = {e["page_event"] for e in last.values() if e["event"] == "acted" and e["op"] in ops}
        # Only the current choice or note text counts. An older choice cannot send a later revision.
        for key in ("notes", "decisions"):
            pending[key] = [row for row in pending[key] if row["seen_actions"][-1] in covered]
        pending["late_actions"] = [row for row in pending["late_actions"] if row["event"] in covered]
        pending["needs_build"] = record.build_status(history)["needs_build"]
        path.unlink()
        return pending if any(pending.values()) else None

    def wait(self) -> dict:
        """Keep listening when a round has already handled everything the author sent."""
        path = local_path(self.paper, SENT)
        refused = 0
        while True:
            if os.path.lexists(path):
                try:
                    with exclusive(self.paper, "record"):
                        pending = self._take()
                    refused = 0
                    if pending:
                        return pending
                except PermissionError:
                    # Windows can briefly deny removal while another program reads the file.
                    refused += 1
                    if refused > 20:
                        raise
            time.sleep(0.25)

    def act(self, payload: dict) -> dict:
        if not isinstance(payload, dict) or set(payload) != {"id", "data"}:
            raise DeskError("Expected a single author action.")
        ident, data = payload["id"], payload["data"]
        if not (_text(ident, 96) and page.EVENT_ID.fullmatch(ident) and isinstance(data, dict)):
            raise DeskError("Invalid action or ID.")
        with exclusive(self.paper, "record"):
            events = self._read()
            snapshot = self.snapshot(events)
            prior = snapshot["events"].get(ident)
            if prior is not None:
                if prior != data:
                    raise DeskError("An action with this ID already exists.")
                return {"written": 0}
            if any(e["event"] == "resolved" and ident in e["held_actions"] for e in events):
                raise DeskError("That action ID was set aside during repair. Refresh this desk and try again.")
            _validate_action(ident, data, snapshot)
            # A pending intake or decision freezes its target immediately, even
            # when the associated build hasn't become a version yet.
            if record.build_status(events)["needs_build"]:
                ref = data["ref"]
                if any((e.get("event") == "noted" and record.page_key(e) == ref) or
                       (e.get("event") == "decided" and e.get("change") == ref) for e in events):
                    raise DeskError("This action was already taken into a round. Wait for its build.")
            return page.drain(self.paper, {ident: data}, "local/" + self.identity)
