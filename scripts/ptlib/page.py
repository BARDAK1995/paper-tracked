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
import shutil
from pathlib import Path

from . import PLUGIN_ROOT, UsageError
from . import record

NOTE_FIELDS = tuple(record.SCHEMA["$defs"]["noted"]["properties"])
NOTE_REQUIRED = tuple(record.SCHEMA["$defs"]["noted"]["required"])
# Fields that only the page keeps. seed writes taken and answered_by, and the page writes created.
PAGE_ONLY = {"taken", "answered_by", "created"}
# The page's events (docs/record-format.md, "The page"). page/desk.html holds the same fold between its "author fold"
# markers, and tests/test_events.py runs both on one session.
EVENT_KINDS = ("note", "note-deleted", "decision", "legacy")
DECISIONS = ("accepted", "rejected", None)
# The fields of a note that the page writes. page_note is the record's, and pt.py fold sets it.
OWNER_FIELDS = {"notes": tuple(f for f in NOTE_FIELDS if f != "page_note") + ("created",),
                "decisions": ("change", "decision", "via", "note")}
EVENT_ID = re.compile(r"^[A-Za-z0-9]+$")
# A note that is already in the record must agree with it on these fields and on its page key.
SAME = ("text", "quote", "target", "version", "page", "rects", "context_before", "context_after")
BATCH = 50
COLLECTIONS = ("meta", "versions", "notes", "changes")


def page_key(note: dict) -> str:
    """The page key of a note, its page_note, or its note id when it has none.

    Before this release the page named notes by their N id, so a note recorded then has its N id as its page key."""
    return note["note"] if note.get("page_note") is None else note["page_note"]


def load_json(path: Path, what: str):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        raise UsageError(f"The {what} file {path} cannot be read as JSON ({err}).") from None


def intake(paper: Path, notes: list, by: str, replies: dict | None = None) -> dict:
    """Write the page's notes that the record lacks, and the replies that it lacks, as one intake operation.

    replies maps note ids of the notes file to the agent's replies, which replace the notes' reply fields."""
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
    last = record.latest(record.read_events(paper))
    events, taken, unchanged, seen = [], [], [], set()
    for index, doc in enumerate(notes, 1):
        if not isinstance(doc, dict):
            raise UsageError(f"Note {index} is not an object.")
        extra = set(doc) - set(NOTE_FIELDS) - PAGE_ONLY
        missing = [field for field in NOTE_REQUIRED if field not in doc]
        if extra or missing:
            raise UsageError(f"Note {index} has unknown fields {sorted(extra)} or lacks {missing}.")
        note = doc["note"]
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
            events.append(event)
            taken.append(note)
            continue
        differs = [f for f in SAME if known.get(f) != doc.get(f)] + (["page_note"] if page_key(known) != page_key(doc) else [])
        if differs:
            raise UsageError(f"The note {note} on the page differs from the note {note} in the record in {differs}. "
                             "A note enters the record once, so the page must hold the record's note.")
        if doc.get("reply") is not None and doc["reply"] != known.get("reply"):
            events.append(event)
            taken.append(note)
        else:
            unchanged.append(note)
    if events:
        record.write_op(paper, "intake", by, events)
    return {"written": taken, "unchanged": unchanged}


def documents(paper: Path) -> dict[str, dict]:
    """The documents of a page that shows the record, by path."""
    settings = record.paper_settings(paper)
    name = settings["paper"]
    last = record.latest(record.read_events(paper))
    # The page's export button names the desk by the last part of its address, which the page cannot learn itself.
    meta = {"paper": name}
    address_event = last.get((f"{name}/page", "page"))
    if address_event:
        meta["desk"] = address_event["url"].rstrip("/").rsplit("/", 1)[-1]
    docs = {"meta/paper": meta}
    answered = {}
    for row in record.export(paper):
        proposed = row["proposed"]
        if proposed is None:
            continue
        change = row["key"].partition("/")[2]
        if proposed["note"]:
            answered.setdefault(proposed["note"], []).append(change)
        docs[f"changes/{change}"] = {
            "change": change, "state": row["state"], "note": proposed["note"], "file": proposed["file"],
            "line": proposed["line"], "before_plain": proposed["before_plain"], "after_plain": proposed["after_plain"],
            "why": proposed["why"], "replaced_by": (row["decided"] or {}).get("replaced_by")}
    for (key, kind), event in last.items():
        paper_name, _, ident = key.partition("/")
        if paper_name != name:
            continue
        if kind == "version":
            docs[f"versions/{ident}"] = {f: event[f] for f in ("version", "commit", "pages", "pdf_sha256")}
        elif kind == "noted":
            docs[f"notes/{ident}"] = {**{f: event[f] for f in NOTE_FIELDS if f in event}, "page_note": page_key(event),
                                      "taken": True, "answered_by": answered.get(ident, [])}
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
        for item in items:
            if not isinstance(item, dict) or not {"id", "data", "version"} <= set(item):
                raise UsageError(f"An item of {collection} in the page file lacks id, data or version.")
            present[f"{collection}/{item['id']}"] = (item["data"], item["version"])
    return present


def seed(paper: Path, page=None) -> dict:
    """The db_write batches that make the page show the record, and the PDFs the page lacks."""
    settings = record.paper_settings(paper)
    docs = documents(paper)
    present = present_documents(page)
    ops = []
    for path, data in docs.items():
        if path not in present:
            ops.append({"op": "set", "path": path, "data": data})
            continue
        old, version = present[path]
        if any(old.get(field) != value for field, value in data.items()):
            ops.append({"op": "merge", "path": path, "data": data, "ifVersion": version})
    pdf = paper / Path(settings["main"]).with_suffix(".pdf")
    on_disk = hashlib.sha256(pdf.read_bytes()).hexdigest() if pdf.is_file() else None
    pdfs = [{"version": data["version"], "commit": data["commit"], "sha256": data["pdf_sha256"],
             "file": pdf.relative_to(paper).as_posix(), "on_disk": data["pdf_sha256"] == on_disk}
            for path, data in docs.items()
            if path.startswith("versions/") and not present.get(path, ({}, 0))[0].get("asset")]
    counts = {c: sum(1 for p in docs if p.startswith(c + "/")) for c in ("notes", "changes", "versions")}
    return {"batches": [ops[i:i + BATCH] for i in range(0, len(ops), BATCH)], "pdfs": pdfs, "counts": counts}


PAGE_SOURCE = PLUGIN_ROOT / "page" / "desk.html"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stage(paper: Path) -> Path:
    """Copy the plugin's page file into .papertracked/, where the publishing tool can read it."""
    copy = paper / ".papertracked" / "page.html"
    shutil.copy(PAGE_SOURCE, copy)
    return copy


def address(paper: Path, url: str | None = None, account: str | None = None, by: str = "agent") -> dict | None:
    """Record the page's address when url is given, and return the latest page event of the paper.

    A recorded address holds in `file` the SHA-256 of the page file that was published, which is the staged copy.
    The returned event says in `outdated` whether the plugin's page file differs from the published one."""
    name = record.paper_settings(paper)["paper"]
    if url is not None:
        if not url.startswith("https://") or not (account or "").strip():
            raise UsageError("A page address needs an https URL and a label for the account that owns the page.")
        copy = paper / ".papertracked" / "page.html"
        if not copy.is_file():
            raise UsageError(f"{copy} is missing, so no page was published from it. Stage it with pt.py page --stage.")
        record.write_op(paper, "page", by, [{"key": f"{name}/page", "event": "page", "url": url,
                                             "account": account.strip(), "file": _sha(copy)}])
    event = record.latest(record.read_events(paper)).get((f"{name}/page", "page"))
    return event and dict(event, outdated=event.get("file") != _sha(PAGE_SOURCE))



def read_listing(path: Path) -> dict[str, dict]:
    """The documents of a db_list result saved with as_file, one JSON object per line, as {id: data}."""
    out = {}
    try:
        lines = path.read_text(encoding="utf-8").split("\n")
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
        out[item["id"]] = item["data"]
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
    last = record.latest(record.read_events(paper))
    noted = [e for (key, kind), e in last.items() if kind == "noted" and key.partition("/")[0] == name]
    known = {page_key(e) for e in noted}
    number = max((int(e["note"][1:]) for e in noted), default=0)
    undecided = {row["key"].partition("/")[2] for row in record.export(paper) if row["state"] == "undecided"}
    state = fold(events)
    notes = []
    for key, note in state["notes"].items():
        if key in known:
            continue
        number += 1
        notes.append({**note, "note": f"N{number}", "page_note": key})
    decisions = [d for c, d in sorted(state["decisions"].items()) if c in undecided]
    return {"notes": notes, "decisions": decisions}


def drain(paper: Path, events: dict, by: str) -> dict:
    """Write every event of the page that the record lacks as an acted event, in one drain operation."""
    fold(events)
    bad = [i for i in events if not EVENT_ID.match(i)]
    if bad:
        raise UsageError(f"The page's events {bad[:3]} have ids that are not letters and digits only.")
    have = {e.get("page_event") for e in record.read_events(paper) if e.get("event") == "acted"}
    new = [{"event": "acted", "page_event": i, "kind": d["kind"], "ref": d.get("ref"), "at": d.get("at") or "",
            "data": {k: v for k, v in d.items() if k not in ("kind", "ref", "at")}}
           for i, d in event_order(events) if i not in have]
    if new:
        record.write_op(paper, "drain", by, new)
    return {"events": len(events), "written": len(new)}
