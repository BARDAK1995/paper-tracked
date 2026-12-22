"""The record of a paper, the events in .papertracked/record/<op>.jsonl.

docs/record-format.md is the contract, and schema/record.schema.json holds the
fields of each event kind. This module writes one operation's file, reads the
record in record order, and joins the events of each change.
"""
import json
import os
import re
import secrets
import shutil
from datetime import datetime, timezone
from pathlib import Path

from . import PLUGIN_ROOT, UsageError, plugin_version

RECORD_FORMAT = 1
PAPER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
OP_KIND = re.compile(r"^[a-z]+$")
OP_FILE = re.compile(r"^([a-z]+)-([0-9]{8}T[0-9]{12}Z)-([0-9a-f]{6})\.jsonl$")
SCHEMA = json.loads((PLUGIN_ROOT / "schema" / "record.schema.json").read_text(encoding="utf-8"))

# The field whose value is the id in an event's key. A page event has the fixed id page.
ID_FIELD = {"noted": "note", "version": "version", "proposed": "change",
            "decided": "change", "excluded": "change", "page": None, "acted": "page_event"}
CHANGE_KINDS = ("proposed", "decided", "excluded")
JSON_TYPES = {"string": str, "integer": int, "boolean": bool, "array": list,
              "object": dict, "null": type(None)}


def record_dir(paper: Path) -> Path:
    return paper / ".papertracked" / "record"


def paper_settings(paper: Path) -> dict:
    """Return the paper's settings, refusing a record format this release does not know."""
    path = paper / ".papertracked" / "paper.json"
    if not path.is_file():
        raise UsageError(f"{paper} has no .papertracked/paper.json. The setup skill writes it.")
    settings = json.loads(path.read_text(encoding="utf-8"))
    form = settings.get("record_format")
    if isinstance(form, int) and form > RECORD_FORMAT:
        raise UsageError(f"The record of {paper} has record_format {form}. This PaperTracked "
                         f"reads format {RECORD_FORMAT} only. Update the plugin.")
    if form != RECORD_FORMAT:
        raise UsageError(f"{path} has record_format {form!r}, which is not a record format.")
    if not PAPER_NAME.match(str(settings.get("paper", ""))):
        raise UsageError(f"{path} names no valid short name in its field paper.")
    return settings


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


def check_event(event: dict) -> None:
    """Refuse an event that the schema does not allow. Only the writer is this strict."""
    kind = event.get("event")
    spec = SCHEMA["$defs"].get(kind)
    if spec is None:
        raise UsageError(f"{kind!r} is not an event kind of record_format {RECORD_FORMAT}.")
    fields = {**SCHEMA["properties"], **spec["properties"]}
    for name in SCHEMA["required"] + spec["required"]:
        if name not in event:
            raise UsageError(f"The {kind} event lacks the field {name}.")
    for name, value in event.items():
        if name not in fields:
            raise UsageError(f"The {kind} event has the field {name}, which the schema does not define.")
        _check_value(kind, name, value, fields[name])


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
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    op = f"{op_kind}-{now.strftime('%Y%m%dT%H%M%S%fZ')}-{secrets.token_hex(3)}"
    common = {"date": now.astimezone().isoformat(timespec="seconds"), "op": op,
              "by": by, "tool": plugin_version()}
    lines = []
    for fields in events:
        kind = fields.get("event")
        if kind not in ID_FIELD:
            raise UsageError(f"{kind!r} is not an event kind of record_format {RECORD_FORMAT}.")
        ident = fields.get(ID_FIELD[kind]) if ID_FIELD[kind] else "page"
        event = {"key": f"{settings['paper']}/{ident}", "event": kind, **common,
                 **{k: v for k, v in fields.items() if k != "event"}}
        check_event(event)
        lines.append(json.dumps(event, ensure_ascii=False))
    return record_dir(paper) / f"{op}.jsonl", "\n".join(lines) + "\n"


def save_op(final: Path, content: str) -> Path:
    """Write a record file once. A temporary file is renamed, so a reader never sees half a file."""
    final.parent.mkdir(parents=True, exist_ok=True)
    temp = final.with_name(f".{final.stem}.tmp")
    with open(temp, "w", encoding="utf-8", newline="\n") as out:
        out.write(content)
    if final.exists():
        temp.unlink()
        raise UsageError(f"The record file {final.name} exists already.")
    os.rename(temp, final)
    return final


def write_op(paper: Path, op_kind: str, by: str, events: list[dict], now: datetime | None = None) -> Path:
    """Write the events of one operation to a new record file, once."""
    return save_op(*make_op(paper, op_kind, by, events, now))


def read_events(paper: Path) -> list[dict]:
    """Return every event of the record in record order.

    Files are read in the order of the UTC time in their names, and a tie is
    broken by the whole name. The lines of a file are read in order. So the
    order depends only on which files exist, and it is the same on every clone.
    """
    paper_settings(paper)
    folder = record_dir(paper)
    if not folder.is_dir():
        return []
    files = []
    for path in folder.iterdir():
        match = OP_FILE.match(path.name)
        if match:
            files.append((match.group(2), path.name, path))
        elif path.suffix == ".jsonl":
            raise UsageError(f"The record file {path.name} does not have the name form <kind>-<UTC time>-<suffix>.jsonl.")
    events = []
    for _, _, path in sorted(files):
        with open(path, encoding="utf-8") as lines:
            for number, line in enumerate(lines, 1):
                if not line.strip():
                    continue
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError as err:
                    raise UsageError(f"{path.name} line {number} is not JSON ({err.msg}).") from None
    return events


def latest(events: list[dict]) -> dict[tuple, dict]:
    """For each key and event kind, the last event in record order. This is the join rule."""
    last = {}
    for event in events:
        last[(event.get("key"), event.get("event"))] = event
    return last


def _change_order(key: str):
    paper, _, ident = key.partition("/")
    number = re.fullmatch(r"C([0-9]+)", ident)
    return (paper, int(number.group(1)) if number else -1, ident)


def export(paper: Path) -> list[dict]:
    """Return one joined object per change, in the order of the change numbers."""
    last = latest(read_events(paper))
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


def undecided(paper: Path) -> dict[str, dict]:
    """The proposed event of each change that has no decision, by change id."""
    return {row["key"].partition("/")[2]: row["proposed"] for row in export(paper)
            if row["state"] == "undecided" and row["proposed"]}


def consolidate(paper: Path, home: Path) -> dict:
    """Copy the paper's record files that are missing in <home>/record/<paper>/.

    Record files are never changed after they are written, so the copy only
    adds files and can run again at any time. Nothing is read back from the
    home folder into a paper.
    """
    settings = paper_settings(paper)
    target = home / "record" / settings["paper"]
    files = sorted(p for p in record_dir(paper).glob("*.jsonl") if OP_FILE.match(p.name)) \
        if record_dir(paper).is_dir() else []
    for path in files:
        there = target / path.name
        if there.exists() and there.read_bytes() != path.read_bytes():
            raise UsageError(f"{there} exists with other content than {path}. Nothing was copied.")
    copied = []
    for path in files:
        there = target / path.name
        if not there.exists():
            target.mkdir(parents=True, exist_ok=True)
            temp = there.with_name(f".{path.stem}.tmp")
            shutil.copyfile(path, temp)
            os.rename(temp, there)
            copied.append(path.name)
    return {"folder": str(target), "copied": len(copied), "present": len(files) - len(copied)}

