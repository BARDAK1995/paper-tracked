"""The style check. It compares the new text of each edit with the patterns of the paper.

The patterns stand in the section "Patterns" of .papertracked/style.md, one
per line, as a regular expression in backticks followed by the reason. A
round runs the check on its edits before it applies them and lists every hit
beside its change. A paper whose file lists no pattern gets no check.
"""
import re
from pathlib import Path

from . import UsageError, local_path
from . import record

HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$")
PATTERN = re.compile(r"^\s*[-*]\s+`([^`]+)`\s*(.*?)\s*$")


def patterns(paper: Path) -> list[tuple[re.Pattern, str, int]]:
    """The patterns of the paper, each with its reason and its line in style.md."""
    record.paper_settings(paper)
    path = local_path(paper, Path(".papertracked/style.md"))
    if not path.is_file():
        return []
    out, inside, comment = [], False, False
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if "<!--" in line and "-->" not in line:
            comment = True
        if comment:
            comment = "-->" not in line
            continue
        heading = HEADING.match(line)
        if heading:
            inside = heading.group(1).lower() == "patterns"
            continue
        match = PATTERN.match(line) if inside else None
        if match:
            try:
                out.append((re.compile(match.group(1), re.IGNORECASE), match.group(2), number))
            except re.error as err:
                raise UsageError(f"style.md line {number} holds the pattern `{match.group(1)}`, which is not a regular expression ({err}).") from None
    return out


def check(paper: Path, edits: list[dict]) -> list[dict]:
    """One entry per edit whose new text matches a pattern, with each hit."""
    found = []
    rules = patterns(paper)
    for index, edit in enumerate(edits, 1):
        hits = [{"pattern": rule.pattern, "reason": reason, "line": line, "text": m.group(0)}
                for rule, reason, line in rules for m in rule.finditer(edit.get("new") or "")]
        if hits:
            found.append({"edit": index, "note": edit.get("note"), "hits": hits})
    return found
