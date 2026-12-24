"""Decide pending changes, and check the record against the source.

A decision removes a tag. Accepting keeps the new text of the change, and
rejecting keeps its old text, each byte for byte. The same run writes one
decided event per removed tag, so a change is pending exactly while its tag
stands in the source. check reports where that invariant fails. When a tag
was removed by hand, decide records the decision that was meant and has no
tag to remove.
"""
import re
from pathlib import Path

from . import UsageError, load_json
from . import accept, actions, macros, page, record, tex

DECISIONS = ("accepted", "rejected")
VIA = ("finalize", "note", "chat")
FIELDS = {"change", "decision", "via", "note", "seen_actions"}


def load_decisions(path: Path) -> list[dict]:
    decisions = load_json(path, "decision")
    if not isinstance(decisions, list) or not decisions:
        raise UsageError(f"The decision file {path} holds no list of decisions.")
    return decisions


def commented_problem(paper: Path, path: Path, tag: tex.Tag) -> str:
    line = tex.line_number(tex.read_source(path), tag.start)
    return tex.damaged(f"{tag.id} is in a comment in {path.relative_to(paper).as_posix()} at line {line}.")


def hidden_problem(paper: Path, files: list[Path], change: str, proposal: dict) -> str | None:
    """Only a change that no command names any more was removed by hand."""
    recorded = paper / proposal["file"]
    if recorded.exists() and not any(recorded.samefile(path) for path in files):
        return (f"{change} was proposed in {proposal['file']}, which is now a link or has another link, so its tags cannot be read. "
                "Put an ordinary copy of the file or folder in its place, then run check again.")
    for path in files:
        text = tex.read_source(path)
        if found := re.search(rf"\\chg\s*\{{{change}(?![0-9])", text):
            return tex.damaged(f"The tag {change} stands in {path.relative_to(paper).as_posix()} at line "
                               f"{tex.line_number(text, found.start())}, but a backslash hides it.")
    return None


def decide(paper: Path, decisions: list[dict], by: str, commit: str | None = None) -> list[dict]:
    """Apply the decisions, write one decide operation, and return what was done."""
    # Resolving a tag can be the only way to get a broken paper building again.
    # Keep a pending upgrade's recovery snapshot intact until it is resolved.
    files = macros.Macros(paper)
    if files.backup.exists():
        raise UsageError("An upgrade of tracked.sty is pending. Finish or cancel it before continuing.")
    if not by.strip():
        raise UsageError("A decision needs the author's name in --by.")
    tags, sources = tex.require_unique_ids(paper), tex.source_files(paper)
    history = record.read_events(paper)
    last = record.latest(history)
    undecided = record.undecided(last)
    choices = page.recorded_choices(history)
    author, _ = actions.partition(last, record.author_events(history))
    seen_ids = actions.receipts(page.event_order(author))
    seen, by_file, events, results = set(), {}, [], []
    for index, decision in enumerate(decisions, 1):
        where = f"Decision {index}"
        if not isinstance(decision, dict) or set(decision) - FIELDS:
            raise UsageError(f"{where} must be an object with the fields {sorted(FIELDS)}.")
        change = decision.get("change")
        if not isinstance(change, str):
            raise UsageError(f"{where} needs a change id.")
        if change in seen:
            raise UsageError(f"{where} decides {change} a second time.")
        seen.add(change)
        if change not in undecided:
            raise UsageError(f"{where} names {change}, which is neither pending nor eligible for a decision. "
                             "The record must contain an undecided proposal. Refresh the inbox or page.")
        if decision.get("decision") not in DECISIONS:
            raise UsageError(f"{where} has decision {decision.get('decision')!r}. It must be accepted or rejected.")
        if decision.get("via") not in VIA:
            raise UsageError(f"{where} has via {decision.get('via')!r}. It must be finalize, note or chat.")
        choice = choices.get(change)
        # The local inbox is authoritative from setup. A hosted change may
        # predate page events, but a known withdrawal invalidates an old file.
        from_desk = decision["via"] == "finalize" and (record.is_local(files.settings) or change in choices)
        receipt = seen_ids["decisions", change]
        offered = {k: v for k, v in decision.items() if k != "seen_actions"}
        if ((choice is not None or from_desk) and offered != choice
                or ("seen_actions" in decision or from_desk) and decision.get("seen_actions", []) != receipt):
            raise UsageError(f"The decision for {change} changed. Refresh the inbox or page "
                             "and confirm the author's choice before deciding.")
        proposal = last[(files.settings["paper"] + "/" + change, "proposed")]
        if change in tags:
            path, tag = tags[change]
            if tag.commented:
                raise UsageError(commented_problem(paper, path, tag))
            problem = tex.proposal_problem(tag, tex.read_source(path), proposal)
            if problem:
                raise UsageError(problem)
            kept = tag.new if decision["decision"] == "accepted" else tag.old
            by_file.setdefault(path, []).append((tag, kept))
            kept_plain, place = tex.plain(kept), path.relative_to(paper).as_posix()
        elif problem := hidden_problem(paper, sources, change, proposal):
            raise UsageError(problem)
        else:
            path = paper / proposal["file"]
            if path in sources:
                by_file.setdefault(path, [])
            kept_plain, place = None, None
        events.append({"event": "decided", "change": change, "decision": decision["decision"],
                       "basis": record.digest(proposal), **actions.consumed(author, receipt),
                       "via": decision["via"], "note": decision.get("note"), "commit": commit,
                       "text_as_decided_plain": kept_plain, "replaced_by": None})
        results.append({"change": change, "decision": decision["decision"], "file": place})

    accepting, refused = {r["change"] for r in results if r["decision"] == "accepted"}, []
    revisions = {}
    for path, removals in by_file.items():
        original = tex.read_source(path)
        rel = path.relative_to(paper).as_posix()
        existing = tex.find_tags(original, rel)
        current = {item.start: item for item in existing}
        edits = []
        for tag, kept in removals:
            if current.get(tag.start) != tag:
                raise UsageError(f"{path} changed during the decision. Review the source before continuing.")
            edits.append(tex.Revision(tag.start, tag.end, kept))
        found = accept.problems(original, existing)
        refused += accept.report(original, existing, {ident: found[ident] for ident in found if ident in accepting}, rel)
        revisions[path] = original, tex.revise(original, existing, edits, rel)
    if refused:
        raise UsageError("\n".join([*refused, accept.WAY_OUT]))
    op = tex.revision_op(paper, "decide", by, events, revisions)
    tex.save_revision(paper, revisions, op, history)
    return results


def tag_problems(paper: Path, events: list[dict], sources: list[Path], tags: dict) -> list[str]:
    """A version and a source check must agree on which tags belong to this record."""
    problems = []
    rows = {row["key"].partition("/")[2]: row for row in record.joined_changes(record.latest(events))}
    for change in sorted(set(tags) | set(rows), key=tex.change_number):
        row = rows.get(change)
        if change in tags and tags[change][1].commented:
            problems.append(commented_problem(paper, *tags[change]))
        elif change in tags and (row is None or row["proposed"] is None):
            problems.append(f"{change} stands in the source, but the record has no change {change}. "
                            "Put the text you want by hand in place of the tag, and keep every word after it.")
        elif change in tags and row["state"] != "undecided":
            problems.append(f"{change} is {row['state']} in the record, but its tag still stands in the source. "
                            "Put the text you want by hand in place of the tag, and keep every word after it.")
        elif change in tags:
            path, tag = tags[change]
            problem = tex.proposal_problem(tag, tex.read_source(path), row["proposed"])
            if problem:
                problems.append(problem)
        elif row["state"] == "undecided":
            problems.append(row["proposed"] and hidden_problem(paper, sources, change, row["proposed"]) or
                            f"{change} is undecided in the record, but its tag is gone from the source. "
                            "Someone removed it by hand. Record the decision that was meant with decide.")
    return problems


def check(paper: Path) -> dict:
    """Compare the record with the source. Return the pending ids and every problem found."""
    raw = record.raw_events(paper)
    events = record.effective_events(raw)
    problems = record.conflicts(events)
    sources = tex.source_files(paper)
    # An older copy comes first. It can be the reason for the other problems, and the next step on it ends its report.
    older = tex.older_copies(paper, sources, raw)
    try:
        tags = tex.require_unique_ids(paper)
    except UsageError as err:
        return {"pending": [], "problems": [*older, *problems, str(err)]}
    active = sorted((ident for ident, (_, tag) in tags.items() if not tag.commented), key=tex.change_number)
    if problems:
        return {"pending": active, "problems": older + problems}
    problems = tag_problems(paper, events, sources, tags)
    unsafe = []
    for path in sources:
        text, rel = tex.read_source(path), path.relative_to(paper).as_posix()
        standing = tex.find_tags(text, rel)
        unsafe += accept.report(text, standing, accept.problems(text, standing), rel)
    if unsafe:
        problems.extend([*unsafe, accept.RECOVERY])
    return {"pending": active, "problems": older + problems}
