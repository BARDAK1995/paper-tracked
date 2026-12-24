"""Preview and record an author's resolution of independent ID allocations.

A row is identified by its complete immutable event, including its operation.
No operation file is edited or hidden from backup. Every ordinary reader applies
the same decisions before joining the remaining rows.
"""
import difflib
import json
import re
from pathlib import Path

from . import UsageError, json_text, local_path, macros, record, storage, tex, write_file
from .record import digest


def _links(row: dict) -> set[str]:
    kind = row["event"]
    refs = set(row.get("seen_actions", []))
    if kind == "noted":
        refs.update((row.get("page_note"), row.get("version")))
    elif kind == "proposed":
        refs.add(row.get("note"))
    elif kind == "decided":
        refs.add(row.get("replaced_by"))
    elif kind == "acted":
        refs.update((row.get("ref"), row["data"].get("version")))
        if row["kind"] == "legacy":
            refs.update(row["data"]["docs"])
    elif kind == "acknowledged":
        refs.update((row["target"], row["action"]))
    refs.discard(None)
    return refs


def _affected(events: list[dict]) -> list[dict]:
    """Follow dependencies, never whole operations. An unrelated row must survive."""
    ids = {e["key"].partition("/")[2] for _, e in record.collisions(events)}
    # A row from a different copy can arrive after the initial resolution.
    # Include its current parent as evidence, without dragging in other
    # proposals that legitimately refer to that same parent.
    parents = set()
    for child, _, parent in record.reference_issues(events):
        ids.add(child["key"].partition("/")[2])
        if parent:
            parents.add(digest(parent))
    candidates = [(e, e["key"].partition("/")[2], _links(e)) for e in events
                  if e.get("event") in record.ID_FIELD and e["event"] not in {"page", "resolved"}]
    while True:
        before = len(ids)
        ids.update(ident for _, ident, links in candidates if links & ids)
        if before == len(ids):
            return [e for e, ident, _ in candidates if ident in ids or digest(e) in parents]


def _choose(rows: list[dict], choices: dict) -> tuple[list[dict], list[dict]]:
    """Both lists are explicit. No implicit discard, no last-writer wins."""
    keep, aside = choices.get("keep"), choices.get("aside")
    if (not isinstance(keep, list) or not isinstance(aside, list) or not aside
            or not all(isinstance(k, str) for k in keep + aside)):
        raise UsageError("Choose which rows to keep and which to set aside.")
    all_ids = set(keep + aside)
    if (len(keep) + len(aside) != len(all_ids) or len(rows) != len(all_ids)
            or all_ids != {digest(row) for row in rows}):
        raise UsageError("Assign every affected row exactly once. Do not include unrelated rows.")
    elected = set(keep)
    kept = [e for e in rows if digest(e) in elected]
    removed = [e for e in rows if digest(e) not in elected]
    for _, row in record.collisions(rows):
        if not any(e["key"] == row["key"] and e["event"] == row["event"] for e in kept):
            raise UsageError(f"Choose an allocation to keep for {row['key']}.")
    if any(record.collisions(kept)):
        raise UsageError("The selected rows still contain competing allocations.")
    return kept, removed


def _archive(removed: list[dict]) -> dict:
    """Also prevent a future drain from replaying an archived page action."""
    reserve = set()
    held = {}
    for row in removed:
        ident = row["key"].partition("/")[2]
        if row["event"] == "acted":
            data = {**row["data"], "kind": row["kind"], "ref": row.get("ref"), "at": row["at"]}
            held.setdefault(ident, []).append(digest(data))
        elif re.fullmatch(r"[NCv][0-9]+", ident):
            reserve.add(ident)
    return {"reserved": sorted(reserve), "held_actions": held}


def _approval(choices: dict, diff_hash: str) -> str:
    return digest([choices["snapshot"], sorted(choices["keep"]), sorted(choices["aside"]),
                   choices.get("tags", []), diff_hash])


def effective(raw: list[dict]) -> list[dict]:
    """Validate each resolution against the named rows, even on a different clone."""
    rows = {digest(e): e for e in raw if e.get("event") != "resolved"}
    retained, excluded = set(), set()
    prior = []
    for event in raw:
        if event.get("event") != "resolved":
            continue
        record.check_event(event)
        selected = event["keep"] + event["aside"]
        if not all(isinstance(k, str) and k in rows for k in selected):
            raise UsageError("A repair refers to missing or changed operations. Restore the original files.")
        selection = set(selected)
        subset = [e for k, e in rows.items() if k in selection]
        _, archived = _choose(_affected(subset + prior), event)
        if (event["approval"] != _approval(event, event["diff_sha256"])
                or any(event[key] != value for key, value in _archive(archived).items())):
            raise UsageError("The recorded repair does not match its approved rows.")
        if retained.intersection(event["aside"]) or excluded.intersection(event["keep"]):
            raise UsageError("Two repairs disagree. Go back to the complete copy of one computer from before "
                             "the two records met. Compare the original repair plans before continuing.")
        retained.update(event["keep"])
        excluded.update(event["aside"])
        prior.append(event)
    return [e for e in raw if digest(e) not in excluded]


def _check_references(kept: list[dict], current: list[dict], removed: list[dict]) -> None:
    last = record.latest(current)
    active = {e["key"].partition("/")[2] for e in last.values()}
    dropped = {e["key"].partition("/")[2] for e in removed} - active
    for row in kept:
        if dropped & _links(row):
            raise UsageError(f"{row['key']} still refers to a row set aside. Review its references.")
        key = row["key"]
        kind = row["event"]
        paper = key.partition("/")[0]
        if kind in ("decided", "excluded") and (key, "proposed") not in last:
            raise UsageError(f"{key} has a decision or exclusion without a proposal.")
        if kind == "proposed" and row["note"] and (paper + "/" + row["note"], "noted") not in last:
            raise UsageError(f"{key} has no selected note.")
        if kind == "noted" and (paper + "/" + row["version"], "version") not in last:
            raise UsageError(f"{key} has no selected PDF version.")
        if kind == "decided" and row.get("replaced_by") and (paper + "/" + row["replaced_by"], "proposed") not in last:
            raise UsageError(f"{key} has no selected replacement.")
        if "corrects" in row and not any(e.get("op") == row["corrects"] and e["key"] == key
                                         and e["event"] == kind for e in current):
            raise UsageError(f"{key} corrects an operation that has not been selected.")
        if kind == "decided":
            proposal = last[key, "proposed"]
            if row.get("basis") not in (None, digest(proposal)):
                raise UsageError(f"The selected decision on {key} belongs to another proposal.")
            text = row["text_as_decided_plain"]
            chosen = "after_plain" if row["decision"] == "accepted" else "before_plain"
            if text is not None and text != proposal[chosen]:
                raise UsageError(f"The selected decision text on {key} differs from the proposal.")
        if kind == "noted" and "basis" in row:
            version = last[paper + "/" + row["version"], "version"]
            if row["basis"] != version["pdf_sha256"]:
                raise UsageError(f"{key} was made on a different PDF. Select its original version.")
        if kind == "proposed" and "basis" in row:
            if row["basis"] != record.note_identity(last[paper + "/" + row["note"], "noted"], last):
                raise UsageError(f"The selected proposal for {key} answers a different note.")
        if kind == "acted":
            claim = row["data"].get("basis")
            if row["kind"] == "decision":
                proposal = last.get((paper + "/" + row["ref"], "proposed"))
                if not proposal or claim not in (None, digest(proposal)):
                    raise UsageError(f"The author's action {key} has no matching proposal.")
            if row["kind"] == "note" and "version" in row["data"]:
                version = last.get((paper + "/" + row["data"]["version"], "version"))
                if not version or claim not in (None, version["pdf_sha256"]):
                    raise UsageError(f"The author's note {key} has no matching PDF.")


def _inputs(paper: Path) -> dict[str, bytes]:
    """Read the actual inputs to one preview. Preserve line endings for recovery."""
    files = macros.Macros(paper)
    if files.backup.exists():
        raise UsageError("Finish or cancel the tracked.sty upgrade before repairing the record.")
    inputs = {}
    paths = (tex.source_files(paper) + record.operation_files(paper)
             + [paper / ".papertracked/paper.json", files.path])
    for path in paths:
        rel = path.relative_to(paper)
        data = local_path(paper, rel).read_bytes()
        if re.search(rb"^(?:<{7}|={7}|>{7})(?:[ \t]|\r?$)", data, re.M):
            raise UsageError(f"Resolve the merge markers in {rel} before choosing a repair.")
        inputs[rel.as_posix()] = data
    return inputs


def _snapshot(inputs: dict) -> str:
    return digest({path: macros.digest(data) for path, data in inputs.items()})


def _history(inputs: dict) -> list[dict]:
    events = []
    for path, data in inputs.items():
        if path.startswith(".papertracked/record/"):
            for event in record.decode_events(path, data):
                if path != f".papertracked/record/{event.get('op')}.jsonl":
                    raise UsageError(f"Check the operation names in {path} before repairing the record.")
                events.append(event)
    return effective(events)


def _sources(inputs: dict):
    for path, data in inputs.items():
        if path.lower().endswith(".tex"):
            source = tex.decode_source(path, data)
            yield path, source, tex.find_tags(source, path)


def _passages(inputs: dict, rows: list[dict]) -> list[dict]:
    """Show the actual merged wording. A line number alone never authorizes an edit."""
    result = []
    for row in rows:
        if row["event"] != "proposed":
            continue
        path, line = row["file"], row["line"]
        lines = tex.decode_source(path, inputs.get(path, b"")).splitlines(keepends=True)
        start = max(line - 3, 0) if 1 <= line <= len(lines) else None
        result.append({"row": digest(row), "file": path, "line": line,
                       "start_line": start + 1 if start is not None else None,
                       "text": "".join(lines[start:line + 2]) if start is not None else ""})
    return result


def _bindings(tags) -> dict:
    if not isinstance(tags, list):
        raise UsageError("Identify identical tags with a list of file, start and row entries.")
    result = {}
    for entry in tags:
        if (not isinstance(entry, dict) or set(entry) != {"file", "start", "row"}
                or not isinstance(entry["file"], str) or type(entry["start"]) is not int
                or not isinstance(entry["row"], str) or (entry["file"], entry["start"]) in result):
            raise UsageError("Assign each ambiguous tag once with its file, start and proposal row ID.")
        result[entry["file"], entry["start"]] = entry["row"]
    return result


def _revisions(inputs: dict, current: list[dict], removed: list[dict], bindings: dict) -> dict[str, tuple[str, str]]:
    """Keep one exact standing proposal. Restore only an identifiable losing tag."""
    elected = record.latest(current)
    pending = record.undecided(elected)
    by_change = {e["change"]: e for (_, kind), e in elected.items() if kind == "proposed"}
    archived = [e for e in removed if e["event"] == "proposed"]
    revisions, found, used = {}, set(), set()
    for path, source, tags in _sources(inputs):
        edits = []
        for tag in tags:
            def matches(row):
                return (row and row["change"] == tag.id and row["file"] == path
                        and not tex.proposal_problem(tag, source, row))

            if tag.commented:
                raise UsageError(f"{tag.id} is in a comment in {path}. Review it before repair.")
            winner = by_change.get(tag.id)
            candidates = [e for e in [winner, *archived] if matches(e)]
            if len(candidates) > 1:
                binding = bindings.pop((path, tag.start), None)
                candidates = [e for e in candidates if digest(e) == binding]
            if len(candidates) != 1 or digest(candidates[0]) in used:
                raise UsageError(f"Cannot uniquely match {tag.id} in {path} at {tag.start}. "
                                 "Review both passages. For identical tags assign each file and start to its row.")
            row = candidates[0]
            used.add(digest(row))
            if row is not winner:
                edits.append(tex.Revision(tag.start, tag.end, tag.old))
            elif tag.id not in pending:
                raise UsageError(f"The selected proposal {tag.id} is already decided but still tagged in {path}.")
            else:
                found.add(tag.id)
        revisions[path] = source, tex.revise(source, tags, edits, path) if edits else source
    if bindings:
        raise UsageError("Assign only the ambiguous source positions shown in this preview.")
    if pending - found:
        raise UsageError(f"No matching source tag for {', '.join(sorted(pending - found))}. "
                         "Restore the selected proposal in the merged source first.")
    return revisions


def _diff(revisions: dict[str, tuple[str, str]]) -> str:
    return "".join(line for path, (source, result) in revisions.items() if source != result for line in difflib.unified_diff(
        source.splitlines(keepends=True), result.splitlines(keepends=True),
        fromfile="a/" + path, tofile="b/" + path))


def _backup(paper: Path, root: Path, inputs: dict) -> None:
    for name, data in inputs.items():
        dest = local_path(paper, root / name)
        before = macros.read_copy(paper, dest)
        if before is None:
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_file(dest, data)
        if local_path(paper, root / name).read_bytes() != data:
            raise UsageError(f"The repair backup of {name} does not match. Review it before continuing.")


def _original(paper: Path, live: dict, snapshot: str, root: Path | None) -> dict:
    if _snapshot(live) == snapshot:
        return live
    # A process may have stopped after replacing a source but before publishing
    # the resolution. Only the original, approved snapshot can resume it.
    if root is not None and local_path(paper, root).is_dir():
        original = {n: macros.read_copy(paper, paper / root / n) for n in live}
        if None not in original.values() and _snapshot(original) == snapshot:
            return original
    raise UsageError("The paper changed since the repair preview. Review its current state again.")


def _validate_live(original: dict, live: dict, revisions: dict) -> None:
    if original.keys() != live.keys():
        raise UsageError("The paper's files changed since the repair preview.")
    for path, before in original.items():
        if live[path] == before:
            continue
        if path in revisions and live[path] == revisions[path][1].encode("utf-8"):
            continue
        if path == ".papertracked/paper.json":
            settings = json.loads(json_text(path, before))
            if settings["record_format"] == 1 and storage.upgraded_settings(settings) == live[path]:
                continue
        raise UsageError(f"{path} changed since the repair preview. Review the paper again.")


def repair(paper: Path, choices: dict | None = None, approve: str | None = None,
           by: str | None = None) -> dict:
    """Inspect, propose or apply a resolution. Only the last step writes any file."""
    if approve is not None:
        if (not re.fullmatch("[0-9a-f]{64}", approve) or not by or not by.strip() or choices is None):
            raise UsageError("Repair needs the preview's approval, the same --choices and the author in --by.")
    live = _inputs(paper)
    history = _history(live)
    affected = _affected(history)
    if choices is None:
        return {"snapshot": _snapshot(live), "conflicts": record.conflicts(history),
                "rows": [{"id": digest(e), "event": e} for e in affected],
                "passages": _passages(live, affected),
                "tags": [{"file": path, "change": tag.id, "start": tag.start,
                          "text": source[tag.start:tag.end]}
                         for path, source, tags in _sources(live) for tag in tags]}
    if (not isinstance(choices, dict) or set(choices) - {"tags"} != {"snapshot", "keep", "aside"}
            or not isinstance(choices["snapshot"], str)
            or not all(isinstance(choices[k], list) and all(isinstance(i, str) for i in choices[k])
                       for k in ("keep", "aside"))):
        raise UsageError("A repair plan needs the snapshot and explicit keep and aside lists from the preview.")
    root = Path(".papertracked/work/repairs") / approve / "original" if approve else None
    if approve:
        for row in history:
            if row["event"] == "resolved" and row["approval"] == approve:
                if _approval(choices, row["diff_sha256"]) != approve:
                    raise UsageError("This approval belongs to a different repair plan.")
                return {"written": 0, "approval": approve}
    original = _original(paper, live, choices["snapshot"], root)
    if not affected:
        raise UsageError("There are no unresolved ID collisions.")
    kept, removed = _choose(affected, choices)
    aside = set(choices["aside"])
    protected = {item for e in history if e["event"] == "resolved" for item in e["keep"]}
    issues = list(record.reference_issues(history))
    invalid = {digest(child) for child, _, _ in issues}
    protected.update(digest(parent) for _, _, parent in issues if parent)
    if (protected - invalid) & aside:
        raise UsageError("Preserve the matching parent and the rows selected by earlier repairs.")
    current = [e for e in history if digest(e) not in aside]
    _check_references(kept, current, removed)
    revisions = _revisions(original, current, removed, _bindings(choices.get("tags", [])))
    _validate_live(original, live, revisions)
    diff = _diff(revisions)
    diff_hash = macros.digest(diff.encode("utf-8"))
    expected = _approval(choices, diff_hash)
    event = {"event": "resolved", "approval": expected, "diff_sha256": diff_hash,
             **choices, **_archive(removed)}
    if approve is not None and approve != expected:
        raise UsageError("The repair approval does not match these choices and source changes.")
    # Approval settles all the sources in the snapshot, including unchanged
    # files and files already written before an interruption.
    op = tex.revision_op(paper, "repair", by or "agent", [event],
                         {paper / name: pair for name, pair in revisions.items()})
    # Preview and application must both pass the join a second copy will perform.
    outgoing = effective(record.raw_events(paper) + record.decode_events(op[0].name, op[1].encode("utf-8")))
    record.require_consistent(outgoing)
    if outgoing[:-1] != current:
        raise UsageError("The record changed during repair. Read the current operations again.")
    if approve is None:
        return {**event, "diff": diff, "passages": _passages(original, affected), "written": 0}
    _backup(paper, root, original)
    storage.prepare(paper)
    latest = _inputs(paper)
    _validate_live(original, latest, revisions)
    live_revisions = {paper / name: (tex.decode_source(name, latest[name]), after)
                      for name, (_, after) in revisions.items()}
    tex.save_revision(paper, live_revisions, op, history)
    return {"written": 1, "approval": expected, "backup": root.as_posix(), "needs_build": True}
