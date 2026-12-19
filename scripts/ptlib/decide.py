"""Decide pending changes, and check the record against the source.

A decision removes a tag. Accepting keeps the new text of the change, and
rejecting keeps its old text, each byte for byte. The same run writes one
decided event per removed tag, so a change is pending exactly while its tag
stands in the source. check reports where that invariant fails. When a tag
was removed by hand, decide records the decision that was meant and has no
tag to remove.
"""
import json
from pathlib import Path

from . import UsageError
from . import record, tex

DECISIONS = ("accepted", "rejected")
VIA = ("finalize", "note", "chat")
FIELDS = {"change", "decision", "via", "note"}


def load_decisions(path: Path) -> list[dict]:
    try:
        decisions = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        raise UsageError(f"The decision file {path} cannot be read as JSON ({err}).") from None
    if not isinstance(decisions, list) or not decisions:
        raise UsageError(f"The decision file {path} holds no list of decisions.")
    return decisions


def pending_tags(paper: Path) -> dict[str, tuple[Path, tex.Tag]]:
    """The tags that stand in the source outside comments, by id. An id that stands twice is refused."""
    return {i: (p, t) for i, (p, t) in tex.require_unique_ids(paper).items() if not t.commented}


def decide(paper: Path, decisions: list[dict], by: str, commit: str | None = None) -> list[dict]:
    """Apply the decisions, write one decide operation, and return what was done."""
    record.paper_settings(paper)
    if not by.strip():
        raise UsageError("A decision needs the author's name in --by.")
    tags = pending_tags(paper)
    undecided = {row["key"].partition("/")[2] for row in record.export(paper) if row["state"] == "undecided"}
    seen, by_file, events, results = set(), {}, [], []
    for index, decision in enumerate(decisions, 1):
        where = f"Decision {index}"
        if not isinstance(decision, dict) or set(decision) - FIELDS:
            raise UsageError(f"{where} must be an object with the fields {sorted(FIELDS)}.")
        change = decision.get("change")
        if change in seen:
            raise UsageError(f"{where} decides {change} a second time.")
        seen.add(change)
        if change not in tags and change not in undecided:
            raise UsageError(f"{where} decides {change}, which is neither pending in the source "
                             "nor undecided in the record.")
        if decision.get("decision") not in DECISIONS:
            raise UsageError(f"{where} has decision {decision.get('decision')!r}. It must be accepted or rejected.")
        if decision.get("via") not in VIA:
            raise UsageError(f"{where} has via {decision.get('via')!r}. It must be finalize, note or chat.")
        if change in tags:
            path, tag = tags[change]
            kept = tag.new if decision["decision"] == "accepted" else tag.old
            by_file.setdefault(path, []).append((tag, kept))
            kept_plain, place = tex.plain(kept), path.relative_to(paper).as_posix()
        else:
            kept_plain, place = None, None
        events.append({"event": "decided", "change": change, "decision": decision["decision"],
                       "via": decision["via"], "note": decision.get("note"), "commit": commit,
                       "text_as_decided_plain": kept_plain, "replaced_by": None})
        results.append({"change": change, "decision": decision["decision"], "file": place})

    op = record.make_op(paper, "decide", by, events)
    for path, removals in by_file.items():
        text = tex.read_source(path)
        for tag, kept in sorted(removals, key=lambda r: r[0].start, reverse=True):
            text = text[:tag.start] + kept + text[tag.end:]
        tex.write_source(path, text)
    record.save_op(*op)
    return results


def check(paper: Path) -> dict:
    """Compare the record with the source. Return the pending ids and every problem found."""
    record.paper_settings(paper)
    problems = []
    try:
        tags = pending_tags(paper)
    except UsageError as err:
        return {"pending": [], "problems": [str(err)]}
    rows = {row["key"].partition("/")[2]: row for row in record.export(paper)}
    for change in sorted(set(tags) | set(rows), key=tex.change_number):
        row = rows.get(change)
        if change in tags and row is None:
            problems.append(f"{change} stands in the source, but the record has no change {change}.")
        elif change in tags and row["state"] != "undecided":
            problems.append(f"{change} is {row['state']} in the record, but its tag still stands in the source.")
        elif change not in tags and row["state"] == "undecided":
            problems.append(f"{change} is undecided in the record, but its tag is gone from the source. "
                            "Someone removed it by hand. Record the decision that was meant with decide.")
    return {"pending": sorted(tags, key=tex.change_number), "problems": problems}
