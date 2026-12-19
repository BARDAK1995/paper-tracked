"""Reading LaTeX source. The \\chg tags, balanced groups, comments and plain text."""
import re
from dataclasses import dataclass
from pathlib import Path

from . import UsageError

TAG_START = re.compile(r"\\chg(?![A-Za-z@])\s*\{")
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
            newline = text.find("\n", i)
            i = len(text) if newline < 0 else newline + 1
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
    line_start = text.rfind("\n", 0, position) + 1
    i = line_start
    while i < position:
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == "%":
            return True
        i += 1
    return False


def find_tags(text: str) -> list[Tag]:
    """Every \\chg command of text, in order, commented ones included."""
    tags = []
    for match in TAG_START.finditer(text):
        try:
            groups, i = [], match.end() - 1
            for _ in range(3):
                while text[i].isspace():
                    i += 1
                if text[i] != "{":
                    raise ValueError("missing group")
                end = group_end(text, i)
                groups.append(text[i + 1:end - 1])
                i = end
        except (ValueError, IndexError):
            continue
        tags.append(Tag(groups[0], groups[1], groups[2], match.start(), i, in_comment(text, match.start())))
    return tags


def change_number(change: str) -> int:
    match = CHANGE_ID.fullmatch(change)
    return int(match.group(1)) if match else 0


def source_files(paper: Path) -> list[Path]:
    """The .tex files of the paper, without the .papertracked folder."""
    files = []
    for path in sorted(paper.rglob("*.tex")):
        relative = path.relative_to(paper)
        if relative.parts[0] == ".papertracked":
            continue
        files.append(path)
    return files


def read_source(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as source:
        return source.read()


def write_source(path: Path, text: str) -> None:
    temp = path.with_name(f".{path.name}.pt-tmp")
    with open(temp, "w", encoding="utf-8", newline="") as out:
        out.write(text)
    temp.replace(path)


def strip_comments(text: str) -> str:
    out, i = [], 0
    while i < len(text):
        c = text[i]
        if c == "\\":
            out.append(text[i:i + 2])
            i += 2
            continue
        if c == "%":
            newline = text.find("\n", i)
            if newline < 0:
                break
            i = newline + 1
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


def require_unique_ids(paper: Path) -> dict[str, tuple[Path, Tag]]:
    """Map each tag id in the paper's source to its file and tag. Refuse an id that stands twice."""
    seen: dict[str, tuple[Path, Tag]] = {}
    for path in source_files(paper):
        for tag in find_tags(read_source(path)):
            if tag.id in seen:
                other = seen[tag.id][0].relative_to(paper).as_posix()
                raise UsageError(f"The tag {tag.id} stands twice, in {other} and in "
                                 f"{path.relative_to(paper).as_posix()}. Give one of them a new id by hand.")
            seen[tag.id] = (path, tag)
    return seen
