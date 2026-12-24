"""Relate immutable author actions to the exact choice or note used in a round."""
from collections import defaultdict
from itertools import groupby
from pathlib import Path

from . import UsageError, record


def subjects(action: dict):
    if action["kind"] == "legacy":
        for ref in action["docs"]:
            yield action["coll"], ref
    else:
        yield ("decisions" if action["kind"] == "decision" else "notes"), action["ref"]


def receipts(ordered) -> dict:
    ids = defaultdict(list)
    for ident, action in ordered:
        for subject in subjects(action):
            ids[subject].append(ident)
    return ids


def consumed(events: dict, ids: list) -> dict:
    """An append-only correction can change the effective contents under one ID."""
    return {"seen_actions": ids, "seen_sha256": {i: record.digest(events[i]) for i in ids}}


def merged(history: list[dict], listing: dict) -> dict:
    """A temporarily incomplete remote read cannot erase a known author action."""
    events = record.author_events(history)
    held = defaultdict(set)
    for row in history:
        if row["event"] == "resolved":
            for key, digests in row["held_actions"].items():
                held[key].update(digests)
    for ident, action in listing.items():
        if not isinstance(action, dict):
            raise UsageError(f"The page's event {ident} is not an object.")
        current = {**action, "ref": action.get("ref"), "at": action.get("at") or ""}
        if ident in held and ident not in events:
            if record.digest(current) in held[ident]:
                continue
            raise UsageError(f"The page changed a set-aside action {ident}. Review the repair and both originals.")
        if ident in events and current != events[ident]:
            raise UsageError(f"The page and record disagree about author action {ident}. Review both copies.")
        events[ident] = current
    return events


def _token(ident: str, target: str, action: dict) -> str:
    return record.digest([ident, target, action])


def context(last: dict) -> dict:
    """Both desk kinds must distinguish reused IDs from unambiguous older ones."""
    fixes = [e for (_, kind), e in last.items() if kind == "resolved"]
    if not fixes:
        return {}
    approved = {k for fix in fixes for k in fix["keep"]}
    reused = {k for fix in fixes for k in fix["reserved"]}
    held = {k for fix in fixes for k in fix["held_actions"]}
    events = {e["page_event"]: e for (_, kind), e in last.items() if kind == "acted"}
    return {"reserved": sorted(reused), "held_actions": sorted(held - events.keys()),
            "confirmed": sorted(k for k, row in events.items() if record.digest(row) in approved)}


def partition(last: dict, events: dict) -> tuple[dict, dict]:
    """A reference from a different copy must never become a choice on this one.

    Keep the complete event stream in the record and in exports. Return a
    separate report even for an action that arrived after an ID was repaired.
    """
    basis = {}
    for (_, kind), row in last.items():
        if kind == "proposed":
            basis[row["change"]] = record.digest(row)
        elif kind == "version":
            basis[row["version"]] = row["pdf_sha256"]
    repair = context(last)
    reserved = set(repair.get("reserved", ()))
    confirmed = set(repair.get("confirmed", ()))
    held = set(repair.get("held_actions", ()))
    reviewed = {e["receipt"] for (_, kind), e in last.items() if kind == "acknowledged"}
    separate = {}

    def detach(key, target, uncertain):
        action = events[key]
        separate[key] = {"event": key, "target": target, "kind": action["kind"], "action": action,
                         "applied": None, "uncertain": uncertain,
                         "reason": ("The original proposal or PDF is uncertain after repair." if uncertain
                                    else "This action belongs to another proposal or PDF."),
                         "acknowledged": _token(key, target, action) in reviewed}

    for ident, action in events.items():
        expected = action.get("basis")
        references = []
        if action.get("kind") == "decision":
            references.append(action.get("ref"))
        elif action.get("kind") == "note":
            references.append(action.get("version"))
        elif action.get("kind") == "legacy":
            references.extend(k if action.get("coll") == "decisions" else d.get("version")
                              for k, d in action["docs"].items())
        for target in references:
            if not isinstance(target, str):
                continue
            if expected is not None and expected != basis.get(target):
                detach(ident, target, False)
                break
            if expected is None and target in reserved and ident not in confirmed:
                detach(ident, target, True)
                break
    for ident, action in events.items():
        ref = action.get("ref")
        if action.get("kind") in ("note", "note-deleted") and ref != ident:
            if ref in separate:
                detach(ident, separate[ref]["target"], separate[ref]["uncertain"])
            elif ref in held:
                detach(ident, ref, True)
    return {k: v for k, v in events.items() if k not in separate}, separate


def _applied(last: dict):
    for (_, kind), event in last.items():
        if kind == "noted":
            yield ("notes", record.page_key(event)), event["note"], event
        if kind == "decided":
            yield ("decisions", event["change"]), event["change"], event


def _prior_receipts(history: list[dict], last: dict, events: dict) -> dict:
    """Reconstruct an older intake or decision from the actions already recorded then.

    Use operation order to select the input to the ordinary desk fold. A reply
    must not move the cutoff past the original intake, even if an action that
    arrived later has an earlier browser time or repeats the same words.
    """
    waiting = {(row["key"], row["event"]): (subject, row) for subject, _, row in _applied(last)
               if "seen_sha256" not in row}
    if not waiting:
        return {}
    from . import page
    prior = defaultdict(dict)
    result = {}
    for _, operation in groupby(history, key=lambda row: row.get("op")):
        rows = list(operation)
        for row in rows:
            match = waiting.pop((row.get("key"), row.get("event")), None)
            if match is None:
                continue
            subject, applied = match
            collection, ref = subject
            earlier = prior[subject]
            doc = page.fold(earlier)[collection].get(ref)
            if doc is None:
                continue
            if collection == "notes":
                # The desk has the page key. Intake assigns the N id and the agent supplies any reply.
                doc = {**doc, "note": applied["note"], "page_note": ref}
                if record.note_differences(doc, applied):
                    continue
            elif any(doc.get(k) != applied.get(k) for k in page.OWNER_FIELDS["decisions"]):
                continue
            result[subject] = consumed(earlier, [i for i, _ in page.event_order(earlier)])
        if not waiting:
            break
        for row in rows:
            if row.get("event") == "acted" and row["page_event"] in events:
                action = record.action_data(row)
                for subject in subjects(action):
                    prior[subject][row["page_event"]] = action
    return result


def reviews(history: list[dict], last: dict, events: dict) -> dict:
    """Expose the same consumed IDs to the CLI and to the page, including named acknowledgments."""
    acknowledged = {e["receipt"] for (_, kind), e in last.items() if kind == "acknowledged"}
    cleared = defaultdict(list)
    if acknowledged:
        for ident, action in events.items():
            for collection, ref in subjects(action):
                if _token(ident, ref, action) in acknowledged:
                    cleared[collection, ref].append(ident)
    result = {}
    earlier = _prior_receipts(history, last, events)
    for subject, _, applied in _applied(last):
        receipt = earlier.get(subject, applied)
        proof = receipt.get("seen_sha256", {})
        seen = [i for i in receipt.get("seen_actions", [])
                if i in events and record.digest(events[i]) == proof.get(i)]
        result[subject] = {"seen": seen, "acknowledged": cleared[subject],
                           "uncertain": "seen_sha256" not in receipt}
    return result


def late(history: list[dict], last: dict, events: dict, ordered: list) -> list:
    """Report individual differences, including withdrawals and changes that cancel out."""
    taken = {subject: (target, row) for subject, target, row in _applied(last)}
    review = reviews(history, last, events)
    result = []
    for ident, action in ordered:
        for subject in subjects(action):
            if subject not in taken:
                continue
            target, applied = taken[subject]
            used = review[subject]
            if ident in used["seen"] or ident in used["acknowledged"]:
                continue
            result.append({"event": ident, "target": target, "action": action, "kind": action["kind"],
                           "applied": applied, "uncertain": used["uncertain"]})
    return result


def acknowledge(paper: Path, ident: str, by: str, target: str | None = None) -> dict:
    """Acknowledge an exact author action without undoing the decision it followed."""
    if not by.strip():
        raise UsageError("Acknowledging an action needs the author's name.")
    history = record.read_events(paper)
    last = record.latest(history)
    events = record.author_events(history)
    if ident not in events:
        raise UsageError("This action is absent from the record. Refresh the desk and drain the listing first.")
    action = events[ident]
    active, separate = partition(last, events)
    if ident in separate:
        name = ref = separate[ident]["target"]
        if target not in (None, name):
            raise UsageError("The action belongs to a different target.")
        done = separate[ident]["acknowledged"]
    else:
        candidates = [(subject, name) for subject, name, _ in _applied(last)
                      if subject in set(subjects(action)) and target in (None, name)]
        if len(candidates) != 1:
            raise UsageError("Choose one recorded note or decision with --target for this action.")
        subject, name = candidates[0]
        ref = subject[1]
        review = reviews(history, last, active)[subject]
        if ident in review["seen"]:
            raise UsageError("This action was already used by the round.")
        done = ident in review["acknowledged"]
    written = 0
    if not done:
        receipt = _token(ident, ref, action)
        record.write_op(paper, "acknowledge", by, [{"event": "acknowledged", "receipt": receipt,
                                                    "action": ident, "target": name}])
        written = 1
    return {"acknowledged": ident, "written": written}
