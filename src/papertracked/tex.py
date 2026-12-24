"""Reading LaTeX source. The \\chg tags, balanced groups, comments and plain text."""
import re
import stat
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

from . import UsageError, local_path, record, redirected, regular_file, write_file

# TeX consumes a pair of backslashes as one control sequence. Only an
# unpaired backslash can introduce a change. Keep its position, not the pairs.
CHANGE_COMMAND = re.compile(r"(?<!\\)(?:\\\\)*(?P<command>\\chg)(?![A-Za-z@])")
CHANGE_ID = re.compile(r"C([0-9]+)")


@dataclass
class Tag:
    """One \\chg{id}{old}{new} in a source text. start and end delimit the whole command."""
    id: str
    old: str
    new: str
    start: int
    end: int
    commented: bool


_LINE_END = re.compile(r"\r\n?|\n")


def line_number(text: str, position: int) -> int:
    """Count physical lines without changing source offsets, including a CR left before an old tag."""
    return 1 + sum(1 for _ in _LINE_END.finditer(text, 0, position))


def _after_comment(text: str, start: int) -> int:
    end = _LINE_END.search(text, start)
    return end.end() if end else len(text)


def group_end(text: str, opening: int) -> int:
    """Return the index after the brace that closes the group opened at text[opening].

    A backslash escapes the next character, and a comment runs to the end of its line.
    """
    depth = 0
    i = opening
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "%":
            i = _after_comment(text, i)
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("unbalanced")


def balanced(text: str) -> bool:
    """True when every brace of text is closed inside it, and no closing brace is unmatched."""
    try:
        return group_end("{" + text + "\n}", 0) == len(text) + 3
    except ValueError:
        return False


def in_comment(text: str, position: int) -> bool:
    line_start = max(text.rfind("\n", 0, position), text.rfind("\r", 0, position)) + 1
    i = line_start
    while i < position:
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == "%":
            return True
        i += 1
    return False


def damaged(what: str) -> str:
    """The way out for a tag that the reader cannot use as it was proposed."""
    return (f"{what} Put the old text back by hand in place of the recorded \\chg command only, and keep every word after it. "
            "Then record the rejection with decide. "
            "The author first clears any Accept of it on the desk. "
            "If the author still wants the change, propose it again in a form that hides nothing. "
            "If the tag is only a copy in a comment, delete the copy. A % in a URL hides the rest of its line, so start a new line after the URL.")


def find_tags(text: str, source: str = "<text>") -> list[Tag]:
    """Read every active command and every identifiable commented tag, or refuse."""
    tags = []
    for match in CHANGE_COMMAND.finditer(text):
        start = match.start("command")
        commented = in_comment(text, start)
        i = match.end()
        while i < len(text) and text[i].isspace():
            i += 1
        ident = CHANGE_ID.match(text, i + 1) if text.startswith("{", i) else None
        # A comment can mention the command. Once it names a change, even a
        # partial tag is evidence that the change was not removed by hand.
        if commented and not ident:
            continue
        try:
            if not ident or not text.startswith("}", ident.end()):
                raise ValueError("missing or invalid change ID")
            i = ident.end() + 1
            bodies = []
            for name in ("old", "new"):
                while i < len(text) and text[i].isspace():
                    i += 1
                if not text.startswith("{", i):
                    raise ValueError(f"missing {name} text group")
                end = group_end(text, i)
                bodies.append(text[i + 1:end - 1])
                i = end
        except ValueError as error:
            line = line_number(text, start)
            label = f" {ident.group()}" if ident else ""
            raise UsageError(damaged(f"Damaged \\chg tag{label} in {source} at line {line} ({error}). No other change can be "
                                     "decided until it is repaired. If a part of the tag is missing, restore the tag.")) from None
        if tags and start < tags[-1].end:
            line = line_number(text, start)
            raise UsageError(f"Tags {tags[-1].id} and {ident.group()} overlap in {source} at line {line}. "
                             "Review the original passage and its record before editing.")
        tags.append(Tag(ident.group(), bodies[0], bodies[1], start, i, commented))
    return tags


@dataclass
class Revision:
    """Replace one span of the original source with plain text or a proposed change."""
    start: int
    end: int
    text: str
    tag: Tag | None = None

    @classmethod
    def proposal(cls, start: int, end: int, change: str, old: str, new: str):
        command = f"\\chg{{{change}}}{{{old}}}{{{new}}}"
        return cls(start, end, command, Tag(change, old, new, start, start + len(command), False))


def revise(text: str, tags: list[Tag], edits: list[Revision], source: str = "<text>") -> str:
    """Verify the full tag sequence after splicing disjoint spans of the original."""
    pieces, expected = [], []
    cursor = shift = index = 0

    def shifted(tag: Tag) -> Tag:
        return replace(tag, start=tag.start + shift, end=tag.end + shift)

    for edit in sorted(edits, key=lambda item: item.start):
        if not cursor <= edit.start <= edit.end <= len(text):
            raise UsageError("The edits overlap or do not fit the source.")
        pieces.extend((text[cursor:edit.start], edit.text))
        while index < len(tags) and tags[index].start < edit.end:
            tag = tags[index]
            index += 1
            if tag.end <= edit.start:
                expected.append(shifted(tag))
            elif tag.start < edit.start or tag.end > edit.end:
                raise UsageError(f"The edit cuts through the pending change {tag.id}.")
        if edit.tag is not None:
            expected.append(shifted(edit.tag))
        shift += len(edit.text) - (edit.end - edit.start)
        cursor = edit.end
    pieces.append(text[cursor:])
    expected.extend(shifted(tag) for tag in tags[index:])
    result = "".join(pieces)
    try:
        kept = find_tags(result, source) == expected
    except UsageError:
        kept = False
    if not kept:
        raise UsageError(f"The edit would hide or alter a change tag in {source}. Check for a % or a backslash at both ends of the passage "
                         "and in the new text. A % earlier on the line, as in a URL or \\verb, hides the rest of the line. "
                         "Then ask the author to start a new line after it, or reply.")
    return result


def change_number(change: str) -> int:
    match = CHANGE_ID.fullmatch(change)
    return int(match.group(1)) if match else 0


def source_files(paper: Path) -> list[Path]:
    """Walk ordinary directories only. Never follow an alias to a source."""
    files = []
    folders = [paper]
    while folders:
        for path in folders.pop().iterdir():
            if path == paper / ".papertracked":
                continue
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISDIR(info.st_mode) and not redirected(info):
                folders.append(path)
            elif path.match("*.tex") and regular_file(info):
                files.append(local_path(paper, path.relative_to(paper)))
    return sorted(files)


def source_index(paper: Path) -> dict[Path, Path]:
    """Map relative source names without resolving a requested path through a link."""
    return {p.relative_to(paper): p for p in source_files(paper)}


def decode_source(path: Path | str, data: bytes) -> str:
    """Keep the original line endings, including in a repair snapshot."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise UsageError(f"{path} is not UTF-8. Save it as UTF-8 or move it out of the paper folder.") from None


def read_source(path: Path) -> str:
    return decode_source(path, path.read_bytes())


def write_source(path: Path, text: str, *, original: str) -> None:
    write_file(path, text.encode("utf-8"), expected=original.encode("utf-8"))


def _source_digest(text: str) -> str:
    """Compare whole source texts across checkouts without changing the bytes we save."""
    return sha256(_LINE_END.sub("\n", text).encode("utf-8")).hexdigest()


def revision_op(paper: Path, kind: str, by: str, events: list[dict],
                revisions: dict[Path, tuple[str, str]]) -> tuple[Path, str]:
    """Record each file the operation settled, including text the author kept as it was."""
    sources = {path.relative_to(paper).as_posix(): {"before": _source_digest(before), "after": _source_digest(after)}
               for path, (before, after) in revisions.items()}
    if sources:
        events = [{**events[0], "sources": sources}, *events[1:]]
    return record.make_op(paper, kind, by, events)


def older_copies(paper: Path, files: list[Path], raw: list[dict]) -> list[str]:
    """Compare ordinary source files with all recorded steps, even those set aside."""
    history = {}
    for event in raw:
        for name, pair in event.get("sources", {}).items():
            history.setdefault(name, []).append((event, pair))
    problems = []
    for path in files:
        name = path.relative_to(paper).as_posix()
        if name not in history:
            continue
        steps = history[name]
        last, result = steps[-1]
        current = _source_digest(read_source(path))
        if current != result["after"] and any(current in (p["before"], p["after"]) for _, p in steps):
            kind = last["op"].partition("-")[0]
            problems.append(f"An older copy of {name} is back. Later changes are missing from it. "
                            f"The last step on this file was {kind} at {last['date']} ({last['op']}).")
    return problems


def save_revision(paper: Path, revisions: dict[Path, tuple[str, str]], op: tuple[Path, str],
                  history: list[dict]) -> None:
    """Save the sources and their operation. On failure undo only our own replacements."""
    final, content = op
    if record.read_events(paper) != history:
        raise UsageError("The record changed. Review the author's latest actions before editing.")
    from . import storage
    storage.ensure(paper)
    attempted = []
    publishing = False
    try:
        for path, (before, after) in revisions.items():
            if before == after:
                continue
            local_path(paper, path.relative_to(paper))
            attempted.append(path)
            write_source(path, after, original=before)
        for path, (_, after) in revisions.items():
            if read_source(local_path(paper, path.relative_to(paper))) != after:
                raise UsageError(f"{path} changed during the revision. Check the paper before continuing.")
        local_path(paper, final.relative_to(paper))
        if record.read_events(paper) != history:
            raise UsageError("The record changed during the revision. Review the latest actions before continuing.")
        publishing = True
        record.save_op(final, content)
    except (Exception, KeyboardInterrupt) as error:
        # An interruption can arrive just after the record's atomic rename.
        if publishing:
            try:
                saved = local_path(paper, final.relative_to(paper)).read_bytes()
            except FileNotFoundError:
                saved = None
            except (OSError, UsageError) as problem:
                raise UsageError(f"Cannot check whether {final} was saved. Review the paper before retrying.") from problem
            if saved == content.encode("utf-8"):
                raise
        conflicts = []
        for path in reversed(attempted):
            before, after = revisions[path]
            try:
                current = read_source(local_path(paper, path.relative_to(paper)))
                if current == before:
                    continue
                if current != after:
                    conflicts.append(str(path))
                    continue
                write_source(path, before, original=after)
            except (OSError, UnicodeError, UsageError):
                conflicts.append(str(path))
        if conflicts:
            raise UsageError(f"{error}\nCould not safely restore {', '.join(conflicts)}. "
                             "Review these files and the paper record before continuing.") from error
        raise


def strip_comments(text: str) -> str:
    out, i = [], 0
    while i < len(text):
        c = text[i]
        if c == "\\":
            out.append(text[i:i + 2])
            i += 2
            continue
        if c == "%":
            i = _after_comment(text, i)
            continue
        out.append(c)
        i += 1
    return "".join(out)


_CITE = re.compile(r"\\(?:[A-Za-z]*cite[A-Za-z]*|ref|eqref|autoref|cref|Cref|pageref)\*?"
                   r"(?:\s*\[[^\]]*\])*\s*\{([^{}]*)\}")
_ESCAPES = {"\\%": "%", "\\&": "&", "\\_": "_", "\\#": "#", "\\$": "$", "\\{": "{", "\\}": "}"}


def plain(tex: str) -> str:
    """An approximate plain text of a LaTeX passage, for reading the record.

    Citations and references become their keys in brackets, math keeps its
    source without the delimiters, commands are dropped and their arguments
    kept. The tex fields of the record are exact. This is not.
    """
    t = strip_comments(tex)
    t = _CITE.sub(lambda m: "[" + m.group(1).strip() + "]", t)
    t = re.sub(r"\\label\s*\{[^{}]*\}", "", t)
    held = {}
    for i, (escape, char) in enumerate(_ESCAPES.items()):
        mark = chr(0xE000 + i)
        held[mark] = char
        t = t.replace(escape, mark)
    t = re.sub(r"\\\\(\[[^\]]*\])?", " ", t)
    t = t.replace("~", " ")
    t = re.sub(r"\$([^$]*)\$", r"\1", t)
    t = re.sub(r"\\\((.*?)\\\)", r"\1", t, flags=re.S)
    t = re.sub(r"\\[A-Za-z@]+\*?(\s*\[[^\]]*\])?", "", t)
    t = re.sub(r"\\.", " ", t)
    t = t.replace("{", "").replace("}", "")
    for mark, char in held.items():
        t = t.replace(mark, char)
    return re.sub(r"\s+", " ", t).strip()


def proposal_problem(tag: Tag, source: str, proposal: dict) -> str | None:
    """The saved after_tex is the complete command, including both bodies."""
    actual = source[tag.start:tag.end].replace("\r\n", "\n")
    expected = proposal["after_tex"].replace("\r\n", "\n")
    if actual != expected:
        return damaged(f"The tag for {tag.id} differs from the recorded proposal. Recorded {expected} and found {actual} in the source. "
                       "To keep wording that you edited in it, restore the recorded tag and ask for that wording as a new change.")
    return None


def require_unique_ids(paper: Path) -> dict[str, tuple[Path, Tag]]:
    """Map each tag id in the paper's source to its file and tag. Refuse an id that stands twice."""
    seen: dict[str, tuple[Path, Tag]] = {}
    for path in source_files(paper):
        for tag in find_tags(read_source(path), path.relative_to(paper).as_posix()):
            if tag.id in seen:
                other = seen[tag.id][0].relative_to(paper).as_posix()
                if path != seen[tag.id][0]:
                    raise UsageError(f"The tag {tag.id} stands twice, in {other} and in {path.relative_to(paper).as_posix()}. "
                                     "The paper folder may hold only one copy of each source. If one of them is an extra copy, "
                                     "move it out of the paper folder or rename it so that it does not end in .tex. "
                                     "If both belong to the paper, keep both and run papertracked check. "
                                     "If it reports a conflicting id, use papertracked repair.")
                raise UsageError(f"The tag {tag.id} stands twice, in {other} and in "
                                 f"{path.relative_to(paper).as_posix()}. Review both operations and the source before continuing.")
            seen[tag.id] = (path, tag)
    return seen
