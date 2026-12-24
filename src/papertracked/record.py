"""The record of a paper, the events in .papertracked/record/<op>.jsonl.

docs/record-format.md is the contract, and schema/record.schema.json holds the
fields of each event kind. This module writes one operation's file, reads the
record in record order, and joins the events of each change.
"""
import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import PACKAGE_ROOT, UsageError, __version__, json_text, load_json, local_path, write_file

RECORD_FORMAT = 2
PAPER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
OP_KIND = re.compile(r"^[a-z]+$")
OP_FILE = re.compile(r"^([a-z]+)-([0-9]{8}T[0-9]{12}Z)-([0-9a-f]{6})\.jsonl$")
SCHEMA = load_json(PACKAGE_ROOT / "schema" / "record.schema.json", "schema")

# The field whose value is the id in an event's key. A page event has the fixed id page.
ID_FIELD = {"noted": "note", "version": "version", "proposed": "change",
            "decided": "change", "excluded": "change", "page": None, "acted": "page_event",
            "acknowledged": "receipt", "resolved": "approval"}
CHANGE_KINDS = ("proposed", "decided", "excluded")
# These fields are part of stored proposal digests. Extending the schema must
# not change the identity of a note that a proposal has already answered.
NOTE_IDENTITY_FIELDS = ("note", "text", "quote", "target", "version", "page", "rects", "figures",
                        "context_before", "context_after")
JSON_TYPES = {"string": str, "integer": int, "boolean": bool, "array": list,
              "object": dict, "null": type(None)}


def digest(value) -> str:
    """Identify one exact JSON value independently of object order and presentation."""
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def record_dir(paper: Path) -> Path:
    return local_path(paper, Path(".papertracked/record"))


def paper_settings(paper: Path) -> dict:
    """Return the paper's settings, refusing a record format this release does not know."""
    path = local_path(paper, Path(".papertracked/paper.json"))
    if not path.is_file():
        raise UsageError(f"{paper} has no .papertracked/paper.json. Use papertracked setup or the setup skill first.")
    settings = load_json(path, "settings")
    if not isinstance(settings, dict):
        raise UsageError(f"{path} must contain a settings object.")
    form = settings.get("record_format")
    if isinstance(form, int) and form > RECORD_FORMAT:
        raise UsageError(f"The record of {paper} has record_format {form}. This PaperTracked "
                         f"reads format {RECORD_FORMAT} only. Update PaperTracked.")
    if type(form) is not int or form not in (1, RECORD_FORMAT):
        raise UsageError(f"{path} has record_format {form!r}, which is not a record format.")
    if not isinstance(settings.get("paper"), str) or not PAPER_NAME.fullmatch(settings["paper"]):
        raise UsageError(f"{path} names no valid short name in its field paper.")
    if form == RECORD_FORMAT and "desk" not in settings:
        raise UsageError("This paper lacks its desk settings. Restore the original paper.json.")
    desk = desk_settings(settings)
    if desk != {"kind": "hosted"} and not (isinstance(desk, dict) and desk.get("kind") == "local"
                                           and isinstance(desk.get("id"), str)
                                           and re.fullmatch("[a-f0-9]{32}", desk["id"])):
        raise UsageError(f"{path} has invalid desk settings. Restore the paper's original settings.")
    return settings


def desk_settings(settings: dict) -> dict:
    """A format-1 paper without a local ID was hosted, even before publication."""
    return settings.get("desk", {"kind": "hosted"})


def is_local(settings: dict) -> bool:
    return desk_settings(settings)["kind"] == "local"


def check_authority(paper: Path, settings: dict, events: list[dict]) -> None:
    """The settings must still describe the desk that owns the record."""
    desk = settings["desk"] if is_local(settings) else None
    if not desk and local_path(paper, Path(".papertracked/desk")).exists():
        raise UsageError("Local desk data exists. Restore the original desk settings before continuing.")
    for event in events:
        if event.get("event") == "page" and desk:
            raise UsageError("This paper already has a hosted page. Do not open a second desk.")
        if event.get("event") == "acted":
            by = event.get("by")
            if (desk and by != "local/" + desk["id"]) or (not desk and isinstance(by, str)
                                                         and re.fullmatch(r"local/[0-9a-f]{32}", by)):
                raise UsageError("Author actions belong to another desk. Restore its settings before continuing.")


def _check_value(kind: str, name: str, value, spec: dict) -> None:
    types = spec.get("type", [])
    types = [types] if isinstance(types, str) else types
    if not any(isinstance(value, JSON_TYPES[t]) and not (t == "integer" and isinstance(value, bool))
               for t in types):
        raise UsageError(f"The {kind} event has {name} = {value!r}, which is not of type {' or '.join(types)}.")
    if "enum" in spec and value not in spec["enum"]:
        raise UsageError(f"The {kind} event has {name} = {value!r}, which is not one of {spec['enum']}.")
    if "pattern" in spec and isinstance(value, str) and not re.search(spec["pattern"], value):
        raise UsageError(f"The {kind} event has {name} = {value!r}, which does not match {spec['pattern']}.")
    if "items" in spec and isinstance(value, list):
        for i, item in enumerate(value):
            _check_value(kind, f"{name}[{i}]", item, spec["items"])


def check_event(event: dict) -> list[str]:
    """Validate required and known fields. Only a writer must reject unknown fields."""
    kind = event.get("event")
    spec = SCHEMA["$defs"].get(kind)
    if spec is None:
        raise UsageError(f"{kind!r} is not an event kind of record_format {RECORD_FORMAT}.")
    fields = {**SCHEMA["properties"], **spec["properties"]}
    for name in SCHEMA["required"] + spec["required"]:
        if name not in event:
            raise UsageError(f"The {kind} event lacks the field {name}.")
    for name, value in event.items():
        if name in fields:
            _check_value(kind, name, value, fields[name])
    return [name for name in event if name not in fields]


def _next_time(paper: Path, wall: datetime) -> datetime:
    """A local append must sort after the history it read, even across clocks."""
    previous = operation_files(paper)
    if not previous:
        return wall
    value = OP_FILE.fullmatch(previous[-1].name)[2]
    try:
        last = datetime.strptime(value, "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc)
        return max(wall, last + timedelta(microseconds=1))
    except (ValueError, OverflowError):
        raise UsageError(f"Check the record time in {previous[-1].name} before continuing.") from None


def make_op(paper: Path, op_kind: str, by: str, events: list[dict],
            now: datetime | None = None) -> tuple[Path, str]:
    """Check the events of one operation and return its record file and content.

    Each event gives its kind in the field event, and its own fields. This
    function adds the key, the date, the op, the author and the tool version.
    Nothing is written, so a caller can check every event before it changes
    any other file.
    """
    settings = paper_settings(paper)
    if not OP_KIND.match(op_kind):
        raise UsageError(f"{op_kind!r} is not an operation kind. It must be lower-case letters.")
    if not events:
        raise UsageError("An operation writes at least one event.")
    wall = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    # Explicit historical operation times retain their original order.
    stamp = wall if now is not None else _next_time(paper, wall)
    op = f"{op_kind}-{stamp.strftime('%Y%m%dT%H%M%S%fZ')}-{secrets.token_hex(3)}"
    common = {"date": wall.astimezone().isoformat(timespec="seconds"), "op": op,
              "by": by, "tool": __version__}
    lines = []
    for fields in events:
        kind = fields.get("event")
        if kind not in ID_FIELD:
            raise UsageError(f"{kind!r} is not an event kind of record_format {RECORD_FORMAT}.")
        ident = fields.get(ID_FIELD[kind]) if ID_FIELD[kind] else "page"
        event = {"key": f"{settings['paper']}/{ident}", "event": kind, **common,
                 **{k: v for k, v in fields.items() if k != "event"}}
        unknown = check_event(event)
        if unknown:
            raise UsageError(f"The {kind} event has the field {unknown[0]}, which the schema does not define.")
        if kind in ("acted", "page"):
            check_authority(paper, settings, [event])
        lines.append(json.dumps(event, ensure_ascii=False))
    return record_dir(paper) / f"{op}.jsonl", "\n".join(lines) + "\n"


def save_op(final: Path, content: str) -> Path:
    """Write a record file once. A temporary file is renamed, so a reader never sees half a file."""
    final.parent.mkdir(parents=True, exist_ok=True)
    temp = final.with_name(f".{final.stem}.tmp")
    # Start cleanup only once exclusive creation has succeeded.
    out = open(temp, "x", encoding="utf-8", newline="\n")
    try:
        with out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        if final.exists():
            raise UsageError(f"The record file {final.name} exists already.")
        os.rename(temp, final)
    except (Exception, KeyboardInterrupt):
        temp.unlink(missing_ok=True)
        raise
    return final


def write_op(paper: Path, op_kind: str, by: str, events: list[dict], now: datetime | None = None) -> Path:
    """Write the events of one operation to a new record file, once."""
    from . import storage
    op = make_op(paper, op_kind, by, events, now)
    storage.ensure(paper)
    return save_op(*op)


def read_events(paper: Path) -> list[dict]:
    """Every normal reader sees the same author-approved resolution of ID conflicts."""
    return effective_events(raw_events(paper))


def effective_events(events: list[dict]) -> list[dict]:
    """Apply the resolutions in a single reading of the operation files."""
    if any(e.get("event") == "resolved" for e in events):
        from . import repair
        return repair.effective(events)
    return events


def operation_files(paper: Path) -> list[Path]:
    """Order by UTC filename time, then full name. Every clone has the same order."""
    paper_settings(paper)
    folder = record_dir(paper)
    if not folder.is_dir():
        return []
    files = []
    for path in folder.iterdir():
        match = OP_FILE.match(path.name)
        if match:
            local_path(paper, path.relative_to(paper))
            files.append((match.group(2), path.name, path))
        elif path.suffix == ".jsonl":
            raise UsageError(f"The record file {path.name} does not have the name form <kind>-<UTC time>-<suffix>.jsonl.")
    return [path for _, _, path in sorted(files)]


def decode_events(name: str, data: bytes) -> list[dict]:
    events = []
    for number, line in enumerate(json_text(name, data).split("\n"), 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as err:
            raise UsageError(f"{name} line {number} is not JSON ({err.msg}).") from None
        if not isinstance(event, dict):
            raise UsageError(f"{name} line {number} must contain an event object.")
        events.append(event)
    return events


def raw_events(paper: Path) -> list[dict]:
    """Return every event, including any rows set aside by a repair."""
    return [e for path in operation_files(paper) for e in decode_events(path.name, path.read_bytes())]


def page_key(note: dict) -> str:
    """The page key of a note, its page_note, or its note id when it has none.

    Before this release the page named notes by their N id, so a note recorded then has its N id as its page key."""
    return note["note"] if note.get("page_note") is None else note["page_note"]


def note_identity(note: dict, last: dict | None = None) -> str:
    """A reply leaves the original note and the PDF it refers to unchanged."""
    content = {f: note.get(f) for f in NOTE_IDENTITY_FIELDS}
    pdf = note.get("basis")
    if pdf is None and last is not None:
        paper = note["key"].partition("/")[0]
        pdf = last.get((f"{paper}/{note['version']}", "version"), {}).get("pdf_sha256")
    return digest([page_key(note), content, pdf])


def note_differences(first: dict, second: dict) -> list[str]:
    """Intake and a join must agree on what a reply can change."""
    changed = [name for name in NOTE_IDENTITY_FIELDS if first.get(name) != second.get(name)]
    if page_key(first) != page_key(second):
        changed.append("page_note")
    return changed


def _same_allocation(first: dict, second: dict) -> bool:
    """A reply or a repeated desk action can refer to an existing allocation."""
    if first["event"] == "noted":
        return (not note_differences(first, second)
                and (first.get("reply") is None or first["reply"] == second.get("reply"))
                and ("basis" not in first or "basis" not in second or first["basis"] == second["basis"]))
    if first["event"] == "decided":
        return all(first.get(k) == second.get(k) for k in ("decision", "note", "replaced_by", "basis",
                                                           "text_as_decided_plain"))
    if first["event"] == "acted":
        return all(first.get(k) == second.get(k) for k in ("page_event", "kind", "ref", "at", "data"))
    # Different operations allocate separate proposals and versions even for identical content.
    return False


def collisions(events: list[dict]):
    """Report independent allocations before a last-event join can hide either one."""
    previous = {}
    for event in events:
        kind = event.get("event")
        if kind not in {"proposed", "version", "noted", "acted", "decided"}:
            continue
        pair = event["key"], kind
        prior = previous.get(pair)
        if (prior and prior["op"] != event["op"] and event.get("corrects") != prior["op"]
                and not _same_allocation(prior, event)):
            yield prior, event
        previous[pair] = event


def reference_issues(events: list[dict]):
    """Check targets after the join, including rows arriving after a repair.

    The operation that first created a replacement identifies it even if a
    correction later amended its fields. Desk actions need separate review
    rather than preventing an author from reading the record.
    """
    last, origins = {}, {}
    for row in events:
        pair = row.get("key"), row.get("event")
        if pair not in last or row.get("corrects") != last[pair].get("op"):
            origins[pair] = row.get("op")
        last[pair] = row
    contested = {(e["key"], e["event"]) for _, e in collisions(events)}
    repairs = [e for e in events if e.get("event") == "resolved"]
    reused = reserved_ids(repairs)
    confirmed = {ident for fix in repairs for ident in fix["keep"]}
    for pair, row in last.items():
        key, kind = pair
        if pair in contested or kind not in {"noted", "proposed", "decided"}:
            continue
        paper = key.partition("/")[0]
        if kind == "noted":
            target, parent_kind = row.get("version"), "version"
        elif kind == "proposed":
            target, parent_kind = row.get("note"), "noted"
        else:
            target, parent_kind = row.get("change"), "proposed"
        if not target:
            continue
        claim = row.get("basis")
        replacement = row.get("replaced_by")
        if replacement and (claim is not None or replacement in reused):
            link = (f"{paper}/{replacement}", "proposed")
            if link not in contested and origins.get(link) != origins[pair]:
                yield row, link, last.get(link)
        parent_pair = (f"{paper}/{target}", parent_kind)
        if parent_pair in contested:
            continue
        parent = last.get(parent_pair)
        if claim is None:
            if target not in reused or digest(row) in confirmed:
                continue
        elif parent is not None:
            if parent_kind == "version":
                expected = parent["pdf_sha256"]
            elif parent_kind == "noted":
                expected = note_identity(parent, last)
            else:
                expected = digest(parent)
            if claim == expected:
                continue
        yield row, parent_pair, parent


def conflicts(events: list[dict]) -> list[str]:
    problems = [f"Conflicting {row['event']} id {row['key']} in {prior['op']} and {row['op']}. "
                "Review both operations and the source with papertracked repair before continuing."
                for prior, row in collisions(events)]
    for row, (key, kind), parent in reference_issues(events):
        place = f"in {parent['op']}" if parent else "missing from this paper"
        problems.append(f"The {row['event']} event for {row['key']} in {row['op']} cannot be matched "
                        f"to the {kind} event for {key} {place}. Review the originals with papertracked repair.")
    return problems


def reserved_ids(events) -> set[str]:
    """IDs retained in the archive after a repair cannot be reused."""
    return {ident for e in events if e.get("event") == "resolved" for ident in e["reserved"]}


def reserved(events, prefix: str) -> int:
    return max((int(ident[1:]) for ident in reserved_ids(events) if ident.startswith(prefix)), default=0)


def require_consistent(events: list[dict]) -> None:
    problems = conflicts(events)
    if problems:
        raise UsageError("\n".join(problems))


def latest(events: list[dict]) -> dict[tuple, dict]:
    """Join by key and kind only after checking the allocated ids."""
    require_consistent(events)
    return {(e.get("key"), e.get("event")): e for e in events}


def action_data(event: dict) -> dict:
    """Recover the desk document from one acted row, before or after a correction."""
    return {**event["data"], "kind": event["kind"], "ref": event["ref"], "at": event["at"]}


def author_events(events: list[dict]) -> dict:
    """Reconstruct the exact author documents, including edits, deletions and reversals."""
    actions = {}
    for event in latest(events).values():
        if event.get("event") != "acted":
            continue
        ident = event["page_event"]
        action = action_data(event)
        if ident in actions and actions[ident] != action:
            raise UsageError("The record has conflicting author actions with the same ID.")
        actions[ident] = action
    return actions


def build_status(events: list[dict]) -> dict:
    """Report unfinished work from the record, including a setup without v1."""
    current = latest(events)
    answered = {row.get("note") for (_, kind), row in current.items() if kind == "proposed"}
    open_notes = [row["note"] for (_, kind), row in current.items()
                  if kind == "noted" and row.get("reply") is None and row["note"] not in answered]
    last = None
    unfinished = []
    for event in reversed(events):
        kind = event.get("event")
        if kind == "version":
            last = event["version"]
            break
        if kind in ("noted", "proposed", "decided", "resolved"):
            unfinished.append({"event": kind, "id": event[ID_FIELD[kind]]})
    return {"last_version": last, "needs_build": last is None or bool(unfinished),
            "unfinished": list(reversed(unfinished)), "open_notes": open_notes}


def _change_order(key: str):
    paper, _, ident = key.partition("/")
    number = re.fullmatch(r"C([0-9]+)", ident)
    return (paper, int(number.group(1)) if number else -1, ident)


def undecided(last: dict[tuple, dict]) -> set[str]:
    """Only a proposal without a decision can be settled or superseded."""
    return {key.partition("/")[2] for key, kind in last
            if kind == "proposed" and (key, "decided") not in last}


def export(paper: Path) -> list[dict]:
    """Return one joined object per change, in the order of the change numbers."""
    return joined_changes(latest(read_events(paper)))


def joined_changes(last: dict[tuple, dict]) -> list[dict]:
    """Join the changes of one snapshot, so a page uses the same record it checked."""
    keys = sorted({key for key, kind in last if kind in CHANGE_KINDS}, key=_change_order)
    rows = []
    for key in keys:
        proposed, decided, excluded = (last.get((key, kind)) for kind in CHANGE_KINDS)
        note = proposed.get("note") if proposed else None
        noted = last.get((f"{key.partition('/')[0]}/{note}", "noted")) if note else None
        rows.append({"key": key,
                     "state": decided["decision"] if decided else "undecided",
                     "proposed": proposed, "decided": decided,
                     "excluded": excluded, "noted": noted})
    return rows


def consolidate(paper: Path, home: Path) -> dict:
    """Copy the paper's record files that are missing in <home>/record/<paper>/.

    Record files are never changed after they are written, so the copy only
    adds files and can run again at any time. Nothing is read back from the
    home folder into a paper.
    """
    settings = paper_settings(paper)
    target = local_path(home, Path("record") / settings["paper"])
    files = sorted(local_path(paper, p.relative_to(paper)) for p in record_dir(paper).glob("*.jsonl")
                   if OP_FILE.fullmatch(p.name))
    to_copy = {}
    for path in files:
        there = local_path(home, target.relative_to(home) / path.name)
        data = path.read_bytes()
        if not there.exists():
            to_copy[there] = data
        elif there.read_bytes() != data:
            raise UsageError(f"{there} exists with other content than {path}. Nothing was copied.")
    if to_copy:
        target.mkdir(parents=True, exist_ok=True)
        for there, data in to_copy.items():
            write_file(there, data)
    return {"folder": str(target), "copied": len(to_copy), "present": len(files) - len(to_copy)}
