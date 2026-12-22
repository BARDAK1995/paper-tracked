"""Apply the changes of a round to the source, and write them to the record.

An edit names a passage of one source file and its new text. The passage is
found by its exact source text, with the words before and after it when the
text alone is not unique, or by the id of a pending change that the edit
replaces. Each edit becomes one \\chg{Cn}{old}{new}, and its old text is
always original text. A pending change that lies wholly inside the passage
is folded into the new change, which means its old text becomes part of the
new change's old text, and it is recorded as superseded by the new change.
A passage that cuts through a pending change is refused, so no change ever
sits inside another.

Every edit is checked before any file is written. When one edit is refused,
nothing is written.
"""
import json
import re
from pathlib import Path

from . import UsageError
from . import accept, record, tex

FIELDS = {"file", "old", "before", "after", "replaces", "new", "note", "why", "origin"}
BLANK_LINE = re.compile(r"\n[ \t]*\r?\n")
BEGIN_END = (("\\begin", re.compile(r"\\begin\s*\{")), ("\\end", re.compile(r"\\end\s*\{")))
VERB_PAR = (("\\verb", re.compile(r"\\verb(?![A-Za-z@])")), ("\\par", re.compile(r"\\par(?![A-Za-z@])")))


def load_edits(path: Path) -> list[dict]:
    try:
        edits = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        raise UsageError(f"The edit file {path} cannot be read as JSON ({err}).") from None
    if not isinstance(edits, list) or not edits:
        raise UsageError(f"The edit file {path} holds no list of edits.")
    return edits


def next_number(paper: Path, source_ids) -> int:
    numbers = [tex.change_number(i) for i in source_ids]
    numbers += [tex.change_number(e.get("change", "")) for e in record.read_events(paper)
                if e.get("event") in record.CHANGE_KINDS]
    return max(numbers, default=0) + 1


def _source_path(paper: Path, name, where: str) -> tuple[Path, str]:
    if not isinstance(name, str) or not name:
        raise UsageError(f"{where} names no file.")
    path = (paper / name).resolve()
    if path not in [p.resolve() for p in tex.source_files(paper)]:
        raise UsageError(f"{where} names {name!r}, which is not a .tex source file of the paper.")
    return path, path.relative_to(paper.resolve()).as_posix()


def _lf_positions(text: str) -> tuple[str, list[int]]:
    """The text with CRLF line ends made LF, and for each of its positions the position in text."""
    # A cut immediately before a normalized newline belongs before both
    # bytes of the source CRLF. Never put just the CR inside a change.
    where = [i for i, c in enumerate(text) if not (c == "\n" and i and text[i - 1] == "\r")]
    where.append(len(text))
    return text.replace("\r\n", "\n"), where


def _lf(value):
    return value.replace("\r\n", "\n") if isinstance(value, str) else value


def _span(text: str, edit: dict, where: str, rel: str) -> tuple[int, int]:
    """The start and end of the edit's passage in text.

    A passage is matched with LF line ends, so a file with CRLF line ends
    matches too, and the positions are mapped back to the file's own text.
    """
    if edit.get("replaces") is not None:
        if any(k in edit for k in ("old", "before", "after")):
            raise UsageError(f"{where} gives replaces together with old, before or after. Give one way.")
        for tag in tex.find_tags(text):
            if tag.id == edit["replaces"] and not tag.commented:
                return tag.start, tag.end
        raise UsageError(f"{where} replaces {edit['replaces']}, which is not a pending change in {rel}.")
    old, before, after = (_lf(edit.get(k, "")) for k in ("old", "before", "after"))
    if not all(isinstance(s, str) for s in (old, before, after)):
        raise UsageError(f"{where} has an old, before or after that is not text.")
    anchor = before + old + after
    if not anchor:
        raise UsageError(f"{where} gives no passage. Give old, or before and after for an insertion.")
    text_lf, position = _lf_positions(text)
    first = text_lf.find(anchor)
    if first < 0:
        raise UsageError(f"{where} gives a passage that does not occur in {rel}.")
    if text_lf.find(anchor, first + 1) >= 0:
        raise UsageError(f"{where} gives a passage that occurs more than once in {rel}. "
                         "Give more of the words before or after it.")
    return position[first + len(before)], position[first + len(before) + len(old)]


def _check_text(where: str, name: str, value: str, refused) -> None:
    if not tex.balanced(value):
        raise UsageError(f"{where} has {name} text whose braces do not balance. One change must sit in one argument.")
    if BLANK_LINE.search(value):
        raise UsageError(f"{where} has {name} text that spans a paragraph break. Split it into one change per paragraph.")
    for command, pattern in refused:
        if pattern.search(value):
            raise UsageError(f"{where} has {name} text that holds {command}. Such text cannot be struck "
                             "through in one argument. Split the change, or answer the note with a reply.")


def apply(paper: Path, edits: list[dict], commit: str | None = None) -> list[dict]:
    """Apply the edits, write one apply operation to the record, and return what was done."""
    record.paper_settings(paper)
    number = next_number(paper, tex.require_unique_ids(paper))
    proposed = record.undecided(paper)
    texts: dict[str, tuple[Path, str]] = {}
    events, results = [], []
    for index, edit in enumerate(edits, 1):
        where = f"Edit {index}"
        if not isinstance(edit, dict):
            raise UsageError(f"{where} is not an object.")
        unknown = set(edit) - FIELDS
        if unknown:
            raise UsageError(f"{where} has the fields {sorted(unknown)}, which an edit does not have.")
        path, rel = _source_path(paper, edit.get("file"), where)
        text = texts[rel][1] if rel in texts else tex.read_source(path)
        new, why = _lf(edit.get("new")), edit.get("why")
        if not isinstance(new, str) or not isinstance(why, str) or not why.strip():
            raise UsageError(f"{where} needs new text and a reason in why.")

        start, end = _span(text, edit, where, rel)
        folded = []
        tags = tex.find_tags(text)
        for tag in tags:
            if tag.end <= start or tag.start >= end:
                continue
            if start <= tag.start and tag.end <= end:
                if tag.commented or tag.id not in proposed:
                    raise UsageError(f"{where} cannot supersede {tag.id} without an active, undecided proposal.")
                tex.require_proposal(tag, text, proposed[tag.id])
                folded.append(tag)
            else:
                raise UsageError(f"{where} gives a passage that cuts through the pending change {tag.id}. "
                                 f"Mark the whole change, or name it in replaces.")
        before_tex = text[start:end]
        old_text, cursor = "", start
        for tag in folded:
            old_text += text[cursor:tag.start] + tag.old
            cursor = tag.end
        old_text += text[cursor:end]

        if _lf(old_text) == new:
            raise UsageError(f"{where} gives new text equal to the old text.")
        _check_text(where, "old", old_text, BEGIN_END + VERB_PAR)
        _check_text(where, "new", new, VERB_PAR)
        if "\r\n" in text:
            new = new.replace("\n", "\r\n")

        change = f"C{number}"
        number += 1
        command = f"\\chg{{{change}}}{{{old_text}}}{{{new}}}"
        text = text[:start] + command + text[end:]
        tex.require_tags(text, [*(t for t in tags if t.end <= start), tex.Tag(change, old_text, new, 0, 0, False),
                                *(t for t in tags if t.start >= end)], f"{where} in {rel}")
        texts[rel] = (path, text)
        line = text.count("\n", 0, start) + 1
        events.append({
            "event": "proposed", "change": change, "note": edit.get("note"), "target": "text",
            "on": "pending" if folded else "original", "origin": edit.get("origin", "agent"),
            "file": rel, "line": line, "commit": commit,
            "before_tex": _lf(before_tex), "before_plain": tex.plain(old_text),
            "after_tex": _lf(command), "after_plain": tex.plain(new),
            "context_before": tex.plain(text[max(0, start - 400):start])[-200:],
            "context_after": tex.plain(text[start + len(command):start + len(command) + 400])[:200],
            "context_flags": [], "why": why})
        for tag in folded:
            events.append({"event": "decided", "change": tag.id, "decision": "superseded", "via": None,
                           "note": None, "commit": commit, "text_as_decided_plain": None,
                           "replaced_by": change})
        results.append({"edit": index, "change": change, "file": rel, "line": line,
                        "superseded": [tag.id for tag in folded]})

    names, refused = {r["change"]: f"Edit {r['edit']}" for r in results}, []
    for rel, (path, text) in texts.items():
        standing, tags = tex.read_source(path), tex.find_tags(text)
        known = accept.problems(standing, tex.find_tags(standing))
        found = {ident: problem for ident, problem in accept.problems(text, tags).items() if ident not in known}
        refused += accept.report(text, tags, found, rel, names)
        refused += [accept.BESIDE] * bool(set(found) - set(names))
    if refused:
        raise UsageError("\n".join(refused))
    op = record.make_op(paper, "apply", "agent", events)
    for path, text in texts.values():
        tex.write_source(path, text)
    record.save_op(*op)
    return results
