"""The page is a view of the record.

The page writes its events, one document per action of the author, never
changed afterwards, and the agent never writes one. The page also writes one
document meta/export__<account id> for each account that exported the desk.
drain writes every event the record lacks into the record as an acted event.
fold gives the author's notes and decisions from the events, which intake and
decide take. seed turns the record into the documents of a page, which are the
notes the record holds, the changes and the versions. Given the page's present
documents, seed writes only what differs, with the document versions that the
page database asks for, so the same command fills a new page and updates one in
use.
"""
import re
import hashlib
import json
from pathlib import Path

from . import PACKAGE_ROOT, UsageError, __version__, json_text, local_path, write_file
from . import actions, macros, record, storage

NOTE_FIELDS = tuple(record.SCHEMA["$defs"]["noted"]["properties"])
NOTE_REQUIRED = tuple(record.SCHEMA["$defs"]["noted"]["required"])
# Fields that only the page keeps. seed writes taken and answered_by, and the page writes created.
PAGE_ONLY = {"taken", "answered_by", "created"}
# The page's events (docs/record-format.md, "The page"). page/desk.html holds the same fold between its "author fold"
# markers, and tests/test_events.py runs both on one session.
EVENT_KINDS = ("note", "note-deleted", "decision", "legacy")
DECISIONS = ("accepted", "rejected", None)
# The fields of a note that the page writes. page_note is the record's, and fold sets it.
OWNER_FIELDS = {"notes": tuple(f for f in NOTE_FIELDS if f != "page_note") + ("created",),
                "decisions": ("change", "decision", "via", "note")}
EVENT_ID = re.compile(r"^[A-Za-z0-9]+$")
BATCH = 50
COLLECTIONS = ("meta", "versions", "notes", "changes")


def intake(paper: Path, notes: list, by: str, replies: dict | None = None) -> dict:
    """Write the page's notes that the record lacks, and the replies that it lacks, as one intake operation.

    replies maps note ids of the notes file to the agent's replies, which replace the notes' reply fields."""
    macros.Macros(paper).require_current()
    settings = record.paper_settings(paper)
    if not by.strip():
        raise UsageError("Intake needs the author's name in --by.")
    if not isinstance(notes, list):
        raise UsageError("The notes file holds no list of notes.")
    replies = {} if replies is None else replies
    if not isinstance(replies, dict) or not all(isinstance(text, str) and text.strip() for text in replies.values()):
        raise UsageError("The replies file holds no object that maps note ids to reply texts.")
    stray = set(replies) - {doc.get("note") for doc in notes if isinstance(doc, dict)}
    if stray:
        raise UsageError(f"The replies name notes that the notes file lacks, {sorted(stray)}.")
    name = settings["paper"]
    history = record.read_events(paper)
    last = record.latest(history)
    author = record.author_events(history)
    pending = _pending(name, history, last, author)
    available = {n["page_note"]: n for n in pending["notes"]}
    reserved = record.reserved_ids(history)
    events, taken, unchanged, seen = [], [], [], set()
    for index, doc in enumerate(notes, 1):
        if not isinstance(doc, dict):
            raise UsageError(f"Note {index} is not an object.")
        extra = set(doc) - set(NOTE_FIELDS) - PAGE_ONLY - {"seen_actions"}
        missing = [field for field in NOTE_REQUIRED if field not in doc]
        if extra or missing:
            raise UsageError(f"Note {index} has unknown fields {sorted(extra)} or lacks {missing}.")
        note = doc["note"]
        if not isinstance(note, str) or (doc.get("page_note") is not None and not isinstance(doc["page_note"], str)):
            raise UsageError(f"Note {index} needs valid note identifiers.")
        if note in seen:
            raise UsageError(f"The note {note} is in the notes file twice.")
        seen.add(note)
        if note in replies:
            doc = {**doc, "reply": replies[note]}
        if (f"{name}/{doc['version']}", "version") not in last:
            raise UsageError(f"The note {note} is on version {doc['version']}, which the record does not hold.")
        event = {"key": f"{name}/{note}", "event": "noted", **{f: doc[f] for f in NOTE_FIELDS if f in doc}}
        known = last.get((event["key"], "noted"))
        if known is None:
            if note in reserved:
                raise UsageError(f"The id {note} is reserved by a repair. Give this note a new number.")
            event["basis"] = last[f"{name}/{doc['version']}", "version"]["pdf_sha256"]
            key = doc.get("page_note")
            expected = available.get(key)
            if expected is not None:
                if (note != expected["note"] or record.note_differences(expected, doc)
                        or doc.get("seen_actions") != expected["seen_actions"]):
                    raise UsageError("A note changed after it was read. Refresh the inbox or page before intake.")
                event.update(actions.consumed(author, expected["seen_actions"]))
            elif ("seen_actions" in doc or (key is not None and
                  (record.is_local(settings) or any(key == a.get("ref") or key in a.get("docs", {})
                                                     for a in author.values())))):
                raise UsageError("A note changed or was withdrawn. Refresh the inbox or page before intake.")
            else:
                event.update(actions.consumed(author, []))
            events.append(event)
            taken.append(note)
            continue
        differs = record.note_differences(known, doc)
        if differs:
            raise UsageError(f"The note {note} on the page differs from the note {note} in the record in {differs}. "
                             "A note enters the record once, so the page must hold the record's note.")
        if doc.get("reply") is not None and doc["reply"] != known.get("reply"):
            if known.get("reply") is not None:
                raise UsageError(f"The note {note} already has a different reply. Review the recorded reply before continuing.")
            if any(a["target"] == note for a in pending["late_actions"]):
                raise UsageError(f"A later action on {note} needs the author's review before replying.")
            for field in ("seen_actions", "seen_sha256"):
                if field in known:
                    event[field] = known[field]
            event["basis"] = last[f"{name}/{doc['version']}", "version"]["pdf_sha256"]
            events.append(event)
            taken.append(note)
        else:
            unchanged.append(note)
    if events:
        record.write_op(paper, "intake", by, events)
    return {"written": taken, "unchanged": unchanged}


def documents(paper: Path) -> dict[str, dict]:
    """The documents of a page that shows the record, by path."""
    return _documents(record.paper_settings(paper), record.read_events(paper))


def _documents(settings: dict, events: list[dict]) -> dict[str, dict]:
    name = settings["paper"]
    last = record.latest(events)
    # The page's export button names the desk by the last part of its address, which the page cannot learn itself.
    meta = {"paper": name}
    address_event = last.get((f"{name}/page", "page"))
    if record.is_local(settings):
        meta["desk"] = settings["desk"]["id"]
    elif address_event:
        meta["desk"] = address_event["url"].rstrip("/").rsplit("/", 1)[-1]
    author = record.author_events(events)
    meta.update(actions.context(last))
    active, separate = actions.partition(last, author)
    if separate:
        meta["reviewed"] = [i for i, item in separate.items() if item["acknowledged"]]
    docs = {"meta/paper": meta}
    reviews = actions.reviews(events, last, active)
    answered = {}
    for row in record.joined_changes(last):
        proposed = row["proposed"]
        if proposed is None:
            continue
        change = row["key"].partition("/")[2]
        if proposed["note"]:
            answered.setdefault(proposed["note"], []).append(change)
        docs[f"changes/{change}"] = {
            "change": change, "state": row["state"], "basis": record.digest(proposed),
            "note": proposed["note"], "file": proposed["file"],
            "line": proposed["line"], "before_plain": proposed["before_plain"], "after_plain": proposed["after_plain"],
            "why": proposed["why"], "replaced_by": (row["decided"] or {}).get("replaced_by")}
        if row["decided"]:
            change_doc = docs[f"changes/{change}"]
            change_doc["review"] = reviews["decisions", change]
            change_doc["decision_note"] = row["decided"]["note"]
    for (key, kind), event in last.items():
        paper_name, _, ident = key.partition("/")
        if paper_name != name:
            continue
        if kind == "version":
            docs[f"versions/{ident}"] = {f: event[f] for f in ("version", "commit", "pages", "pdf_sha256")}
        elif kind == "noted":
            docs[f"notes/{ident}"] = {**{f: event[f] for f in NOTE_FIELDS if f in event}, "page_note": record.page_key(event),
                                      "taken": True, "answered_by": answered.get(ident, []),
                                      "review": reviews["notes", record.page_key(event)]}
    return docs


def present_documents(page) -> dict[str, tuple[dict, int]]:
    """The page's documents as db_list gives them, as {path: (data, version)}.

    The page file is an object with one list per collection, each item holding
    the document's id, its data and its version.
    """
    if page is None:
        return {}
    if not isinstance(page, dict) or set(page) - set(COLLECTIONS):
        raise UsageError(f"The page file must be an object with lists named {', '.join(COLLECTIONS)}.")
    present = {}
    for collection, items in page.items():
        if not isinstance(items, list):
            raise UsageError(f"The page listing for {collection} must be a list.")
        for item in items:
            if (not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]
                    or not isinstance(item.get("data"), dict) or item.get("version") is None):
                raise UsageError(f"An item of {collection} in the page file lacks id, data or version.")
            path = f"{collection}/{item['id']}"
            if path in present:
                raise UsageError(f"The page lists {path} twice. Read all collections again before publishing.")
            present[path] = (item["data"], item["version"])
    return present


def _check_publication(existing: dict, docs: dict, events: list[dict]) -> None:
    """Document versions guard concurrent writes. They cannot identify a passage.

    Check the whole listing before offering any batch. The author's old, untaken
    notes can still be awaiting conversion. Only an exact archived original
    permits its edited version to replace it.
    """
    for path, (old, _) in existing.items():
        collection, _, ident = path.partition("/")
        if collection == "meta" and path != "meta/paper":
            continue
        open_note = collection == "notes" and old.get("taken") is not True
        if path not in docs:
            if open_note:
                continue
            raise UsageError(f"The page holds {path} without a matching record entry. "
                             "Compare both histories before updating the page.")
        new = docs[path]
        if collection == "versions":
            if old.get("asset") and not old.get("pdf_sha256"):
                raise UsageError(f"The page's {path} has an asset without a PDF digest. Check the original PDF.")
            fields = ("version", "pdf_sha256", "pages")
        elif collection == "notes":
            if (old.get("page_note") or ident) != new["page_note"]:
                raise UsageError(f"The page's {path} identifies another note. Review the original note before publishing.")
            fields = [name for name in NOTE_FIELDS if name not in ("reply", "page_note")]
            if (open_note and old.get("text") != new["text"]
                    and any(a["kind"] == "legacy" and a["coll"] == "notes" and a["docs"].get(ident) == old
                            for a in record.author_events(events).values())):
                fields.remove("text")
        elif collection == "changes":
            fields = ["change", "basis", "note", "file", "line", "before_plain", "after_plain", "why"]
            if old.get("state") not in (None, "undecided"):
                fields.extend(("state", "decision_note", "replaced_by"))
            if new["state"] == "undecided" and (old.get("review") or old.get("decision_note")):
                raise UsageError(f"The page's {path} already has a decision. Check both copies before publishing.")
        else:
            fields = ("paper", "desk")
        if any(k in old and old[k] != new.get(k) for k in fields):
            raise UsageError(f"The page's {path} differs from the recorded {collection} data. "
                             "Review both originals before publishing.")


def seed(paper: Path, page=None) -> dict:
    """The db_write batches that make the page show the record, and the PDFs the page lacks."""
    macros.Macros(paper).require_current()
    events = record.read_events(paper)
    if record.build_status(events)["needs_build"]:
        raise UsageError("Work is waiting for a successful build. Record the version before updating the page.")
    settings = record.paper_settings(paper)
    docs = _documents(settings, events)
    present = present_documents(page)
    _check_publication(present, docs, events)
    ops = []
    for path, data in docs.items():
        if path not in present:
            ops.append({"op": "set", "path": path, "data": data})
            continue
        old, version = present[path]
        if any(old.get(field) != value for field, value in data.items()):
            ops.append({"op": "merge", "path": path, "data": data, "ifVersion": version})
    pdfs = []
    for path, data in docs.items():
        if not path.startswith("versions/"):
            continue
        old = present.get(path, ({}, 0))[0]
        digest = data["pdf_sha256"]
        if old.get("asset"):
            continue
        pdf = storage.pdf_path(paper, digest)
        content = macros.read_copy(paper, pdf)
        pdfs.append({"version": data["version"], "commit": data["commit"], "sha256": digest,
                     "file": pdf.relative_to(paper).as_posix(),
                     "on_disk": content is not None and macros.digest(content) == digest})
    counts = {c: sum(1 for p in docs if p.startswith(c + "/")) for c in ("notes", "changes", "versions")}
    return {"batches": [ops[i:i + BATCH] for i in range(0, len(ops), BATCH)], "pdfs": pdfs, "counts": counts}


PAGE_SOURCE = PACKAGE_ROOT / "page" / "desk.html"
HOSTED_META = '<meta name="claude:search" content="A paper revision desk. The author reads the compiled PDF of a paper, selects text and writes notes on it, and accepts or rejects the tracked changes that answer the notes. The PDF fills the left side and a panel of notes and changes sits on the right, like a review tool for manuscripts.">'
HOSTED_VIEWER = """<script src="https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js" integrity="sha384-/1qUCSGwTur9vjf/z9lmu/eCUYbpOTgSjmpbMQZ1/CtX2v/WcAIKqRv+U1DUCG6e" crossorigin="anonymous"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js" integrity="sha384-SnzOobpRMLXZ52iJvZm/C0fYw0OQemTXzTjIsdsfMcrCtCEe9qgzxTd3RSklO5x2" crossorigin="anonymous"></script>"""
LOCAL_CONTROLS = '<button id="stopDesk" type="button" title="Stop sharing this paper with this browser">Stop desk</button>'


def render(kind: str) -> str:
    """Assemble a desk with exactly one storage and PDF provider."""
    if kind not in ("hosted", "local"):
        raise UsageError("Unknown desk kind.")
    hosted = kind == "hosted"
    script = PAGE_SOURCE.with_name("claude.js" if hosted else "local.js")
    return (PAGE_SOURCE.read_text(encoding="utf-8")
            .replace("<!-- hosted metadata -->", HOSTED_META if hosted else "")
            .replace("<!-- viewer scripts -->", HOSTED_VIEWER if hosted else "")
            .replace("<!-- desk controls -->", "" if hosted else LOCAL_CONTROLS)
            .replace("{{version}}", __version__)
            .replace("{{notes hint}}", "When your notes are written, press Send. The request goes to Claude Code when a session is listening. Otherwise it is copied for you to paste."
                     if hosted else "Saved notes go to your local inbox. Send hands them to a waiting assistant, or copies a request for one.")
            .replace("{{changes hint}}", "When you are done, press Send."
                     if hosted else "Press your choice again to undo it. Apply decisions from the command line or press Send.")
            .replace("{{missing pdf}}", "is not on this page. The next round can add it." if hosted
                     else "is not on this computer. Copy the folder .papertracked/pdfs from the other computer, "
                          "or build the paper and record a new version.")
            .replace("{{chat}}", "Claude Code" if hosted else "your chat")
            .replace("/* desk provider */", script.read_text(encoding="utf-8")))


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stage(paper: Path) -> Path:
    """Stage the complete hosted artifact where the publishing tool can read it."""
    copy = local_path(paper, Path(".papertracked/page.html"))
    previous = macros.read_copy(paper, copy)
    storage.ensure(paper)
    write_file(copy, render("hosted").encode("utf-8"), expected=previous)
    return copy


def _release(value) -> tuple[int, int, int] | None:
    """Compare only complete numeric releases understood by this engine."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
        return None
    try:
        major, minor, patch = value.split(".")
        return int(major), int(minor), int(patch)
    except ValueError:
        return None


def address(paper: Path, url: str | None = None, account: str | None = None, by: str = "agent") -> dict | None:
    """Record the page's address when url is given, and return the latest page event of the paper.

    A recorded address holds in `file` the SHA-256 of the page file that was published, which is the staged copy.
    Recommend replacement only when a newer engine has a different file."""
    name = record.paper_settings(paper)["paper"]
    events = record.read_events(paper)
    record.require_consistent(events)
    if url is not None:
        if not url.startswith("https://") or not (account or "").strip():
            raise UsageError("A page address needs an https URL and a label for the account that owns the page.")
        copy = local_path(paper, Path(".papertracked/page.html"))
        if not copy.is_file():
            raise UsageError(f"{copy} is missing. Stage it with papertracked page --stage.")
        if macros.read_copy(paper, copy) != render("hosted").encode("utf-8"):
            raise UsageError("The staged page differs from this release. Stage the page again before publishing.")
        record.write_op(paper, "page", by, [{"key": f"{name}/page", "event": "page", "url": url,
                                             "account": account.strip(), "file": _sha(copy)}])
        events = record.read_events(paper)
    event = record.latest(events).get((f"{name}/page", "page"))
    if not event:
        return None
    published = _release(event.get("tool"))
    installed = _release(__version__)
    if published is None or installed is None:
        return dict(event, outdated=False, warning="Cannot compare the page and engine releases. Keep the existing page.")
    changed = event.get("file") != macros.digest(render("hosted").encode("utf-8"))
    return dict(event, outdated=changed and installed > published)


def read_listing(path: Path) -> dict[str, dict]:
    """The documents of a db_list result saved with as_file, one JSON object per line, as {id: data}."""
    out = {}
    try:
        lines = json_text(path, path.read_bytes()).split("\n")
    except OSError as err:
        raise UsageError(f"The listing {path} cannot be read ({err}).") from None
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as err:
            raise UsageError(f"{path.name} line {number} is not JSON ({err.msg}).") from None
        if not isinstance(item, dict) or "id" not in item:
            raise UsageError(f"{path.name} line {number} holds no document with an id.")
        if not isinstance(item.get("data"), dict):
            raise UsageError(f"The document {item['id']} on line {number} of {path.name} came without its data. "
                             "db_list gives no data for a document that is too large, and the page cannot be read "
                             "without it.")
        ident = item["id"]
        if not isinstance(ident, str) or not ident:
            raise UsageError(f"{path.name} line {number} has an invalid document id.")
        if ident in out and out[ident] != item["data"]:
            raise UsageError(f"The listing has conflicting documents for {ident}. Read the page again.")
        out[ident] = item["data"]
    return out


def check_page_event(ident: str, data) -> None:
    """Refuse an event of the page that the fold cannot read, with a message that names its id."""
    if not isinstance(data, dict):
        raise UsageError(f"The page's event {ident} is not an object.")
    kind = data.get("kind")
    if kind not in EVENT_KINDS:
        raise UsageError(f"The page's event {ident} has the kind {kind!r}, which is none of {', '.join(EVENT_KINDS)}.")
    if "at" in data and not isinstance(data["at"], str):
        raise UsageError(f"The page's event {ident} has the time at = {data['at']!r}, which is not a string.")
    if kind == "legacy":
        docs = data.get("docs")
        if data.get("coll") not in ("notes", "decisions") or not isinstance(docs, dict) \
                or not all(isinstance(doc, dict) for doc in docs.values()):
            raise UsageError(f"The legacy event {ident} needs coll notes or decisions, and docs, an object of documents.")
    elif not isinstance(data.get("ref"), str) or not data["ref"]:
        raise UsageError(f"The page's event {ident} of kind {kind} names no note or change in ref.")
    if kind == "decision" and data.get("decision") not in DECISIONS:
        raise UsageError(f"The decision event {ident} has the decision {data['decision']!r}, "
                         "which is none of accepted, rejected and null.")


def event_order(events: dict) -> list:
    """The events as (id, data), in the order the fold reads them, by the page's time at and then by id."""
    return sorted(events.items(), key=lambda e: (e[1].get("at") or "", e[0]))


def legacy_order(docs: dict) -> list:
    """The ids of a legacy event's documents in the order the fold reads them, shorter ids first, so N9 before N10."""
    return sorted(docs, key=lambda i: (len(i), i))


def fold(events: dict) -> dict:
    """The author's notes and decisions, {"notes": {key: fields}, "decisions": {id: fields}}, from the page's events.

    A note is keyed by its page key, the id of the event that created it, or the old N id of a legacy note. For one
    note or change the last event in event_order counts. The notes come in fold order, the order of the events that
    created them. A legacy event holds documents that a page from before events wrote, and it is the base state of
    those documents."""
    for ident, data in events.items():
        check_page_event(ident, data)
    state = {"notes": {}, "decisions": {}}
    for ident, data in event_order(events):
        kind, ref = data["kind"], data.get("ref")
        if kind == "legacy":
            for doc_id in legacy_order(data["docs"]):
                doc = data["docs"][doc_id]
                state[data["coll"]][doc_id] = {f: doc[f] for f in OWNER_FIELDS[data["coll"]] if f in doc}
        elif kind == "note":
            # Only the creation event can open a note. Preserve later edits
            # in the raw history, even when deletion made them ineffective.
            if ident != ref and ref not in state["notes"]:
                continue
            state["notes"][ref] = {**state["notes"].get(ref, {}),
                                   **{f: data[f] for f in OWNER_FIELDS["notes"] if f in data}, "note": ref}
        elif kind == "note-deleted":
            state["notes"].pop(ref, None)
        elif data.get("decision") is None:
            state["decisions"].pop(ref, None)
        else:
            state["decisions"][ref] = {"change": ref, "decision": data["decision"], "via": "finalize",
                                       "note": data.get("note")}
    return state


def recorded_choices(history: list[dict]) -> dict[str, dict | None]:
    """A missing choice and an explicit withdrawal are different when replaying a decision file."""
    events = record.author_events(history)
    active, _ = actions.partition(record.latest(history), events)
    choices = {e["ref"]: None for e in events.values() if e["kind"] == "decision"}
    choices.update(fold(active)["decisions"])
    return choices


def view(events: dict, notes: dict) -> dict:
    """What the page shows. Each document of notes ({id: data}) that has taken true is shown as seed wrote it, and the
    fold's note whose key is that document's page_note is hidden. Every other note of the fold is an open note, and
    the decisions are those of the fold."""
    state = fold(events)
    held = {ident: doc for ident, doc in notes.items() if doc.get("taken") is True}
    hidden = {doc.get("page_note") for doc in held.values()}
    shown = {key: note for key, note in state["notes"].items() if key not in hidden}
    return {"notes": {**shown, **held}, "decisions": state["decisions"]}


def pending(paper: Path, events: dict) -> dict:
    """The notes the record lacks and the decisions on undecided changes, as intake and decide take them.

    A note of the fold whose key is the page key of no noted event in the record is new. The new notes get the
    N ids after the highest note id of the record, in fold order, and each keeps its key in page_note."""
    name = record.paper_settings(paper)["paper"]
    history = record.read_events(paper)
    return _pending(name, history, record.latest(history), actions.merged(history, events))


def _pending(name: str, history: list[dict], last: dict, events: dict) -> dict:
    noted = [e for (key, kind), e in last.items() if kind == "noted" and key.partition("/")[0] == name]
    known = {record.page_key(e) for e in noted}
    number = max([record.reserved(last.values(), "N"), *(int(e["note"][1:]) for e in noted)])
    undecided = record.undecided(last)
    for ident, data in events.items():
        check_page_event(ident, data)
    active, separate = actions.partition(last, events)
    state = fold(active)
    ordered = event_order(active)
    seen = actions.receipts(ordered)
    notes = []
    for key, note in state["notes"].items():
        if key in known:
            continue
        number += 1
        notes.append({**note, "note": f"N{number}", "page_note": key, "seen_actions": seen["notes", key]})
    decisions = [{**d, "seen_actions": seen["decisions", c]}
                 for c, d in sorted(state["decisions"].items()) if c in undecided]
    late = {i: [] for i in events}
    for row in actions.late(history, last, active, ordered):
        late[row["event"]].append(row)
    for ident, item in separate.items():
        if not item["acknowledged"]:
            late[ident].append(item)
    return {"notes": notes, "decisions": decisions,
            "late_actions": [item for ident, _ in event_order(events) for item in late[ident]]}


def drain(paper: Path, events: dict, by: str) -> dict:
    """Write every event of the page that the record lacks as an acted event, in one drain operation."""
    fold(events)
    bad = [i for i in events if not EVENT_ID.match(i)]
    if bad:
        raise UsageError(f"The page's events {bad[:3]} have ids that are not letters and digits only.")
    history = record.read_events(paper)
    record.require_consistent(history)
    have = record.author_events(history)
    combined = actions.merged(history, events)
    new = []
    for ident, action in event_order(combined):
        if ident in have:
            continue
        new.append({"event": "acted", "page_event": ident, "kind": action["kind"],
                    "ref": action["ref"], "at": action["at"],
                    "data": {k: v for k, v in action.items() if k not in ("kind", "ref", "at")}})
    if new:
        record.write_op(paper, "drain", by, new)
    return {"events": len(events), "written": len(new)}
