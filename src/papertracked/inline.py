"""Check whether each side of a change fits its original place in a LaTeX file."""
import re
from dataclasses import dataclass

from . import UsageError, tex

# A control symbol consumes the escaped character, including \%, \$ and \&.
CONTROL = re.compile(r"\\(?:[a-zA-Z@]+|[^\n])")
EMPTY_LINE = re.compile(r"\n[ \t]*\r?\n")
TOKEN = re.compile(CONTROL.pattern + r"|%[^\n]*|[$^_{}&]|" + EMPTY_LINE.pattern)
OPTION_TOKEN = re.compile(TOKEN.pattern + r"|\]")
OUTER = {"math", "displaymath", "equation", "eqnarray", "align", "alignat", "flalign", "gather",
         "multline", "xalignat", "xxalignat"}
# A whole inner block is one object in its containing formula. Its cells and
# rows belong to that block, even when an outer alignment surrounds the formula.
INNER = {"aligned", "alignedat", "gathered", "split", "cases", "dcases", "rcases", "array",
         "matrix", "pmatrix", "bmatrix", "Bmatrix", "vmatrix", "Vmatrix", "smallmatrix", "subarray"}
VERBATIM = {"verbatim", "Verbatim", "lstlisting", "minted"}
DELIMITERS = {"$": "$", "$$": "$$", r"\(": r"\)", r"\[": r"\]"}
BREAK = {r"\\", r"\newline", r"\linebreak", r"\cr", r"\tabularnewline"}
INFIX = {r"\over", r"\atop", r"\above", r"\choose", r"\brack", r"\brace",
         r"\overwithdelims", r"\atopwithdelims", r"\abovewithdelims"}
PAIR = {r"\left", r"\middle", r"\right"}
MARKERS = {r"\label", r"\tag"}
# These operators consume arguments before TeX can read the next math atom.
MATH_ARGUMENTS = {"^": 1, "_": 1, r"\sqrt": 1, r"\frac": 2, r"\dfrac": 2, r"\tfrac": 2,
                  r"\cfrac": 2, r"\binom": 2, r"\dbinom": 2, r"\tbinom": 2}
TEXT = {r"\text", r"\mbox", r"\textnormal", r"\textrm", r"\textsf", r"\texttt", r"\textbf", r"\textit"}


def _spaces(text: str, i: int) -> int:
    """TeX can look across comments and whitespace for a following argument."""
    while i < len(text):
        if text[i].isspace():
            i += 1
        elif text[i] == "%":
            nl = text.find("\n", i)
            i = len(text) if nl == -1 else nl + 1
        else:
            break
    return i


def _option_end(text: str, end: int, cmd: str) -> int:
    i = _spaces(text, end)
    if cmd in BREAK and text.startswith("*", i):
        if EMPTY_LINE.search(text, end, i):
            return end
        end = i + 1
        i = _spaces(text, end)
    if not text.startswith("[", i) or (cmd in BREAK and EMPTY_LINE.search(text, end, i)):
        return end
    # A bracket in the next row may be ordinary text. Only claim it when
    # the option closes in this cell, outside comments and braced dimensions.
    i += 1
    while match := OPTION_TOKEN.search(text, i):
        token, i = match.group(), match.end()
        if cmd in BREAK and (token in {r"\\", "&", "$", "}", r"\end"} or token.startswith("\n")):
            return end
        if token == "}":
            raise ValueError("leaves an option open at the end of a brace group")
        if token == "]":
            return i
        if token == "{":
            try:
                i = tex.group_end(text, match.start())
            except ValueError:
                break
    return end if cmd in BREAK else len(text)


def _argument(text: str, end: int) -> tuple[int, int]:
    """One undelimited TeX argument is a brace group or a single token."""
    start = _spaces(text, end)
    if start == len(text) or text[start] in "}&$^_":
        raise ValueError("leaves a command without its required argument")
    if text[start] == "{":
        return start, tex.group_end(text, start)
    token = CONTROL.match(text, start)
    return start, token.end() if token else start + 1


def _header(text: str, end: int, name: str) -> tuple[int, str]:
    """Read the environment's header up to its last argument or the group boundary."""
    env = name.removesuffix("*")
    fields = []
    if name == "tabular*":
        fields.append("width")
    if env in {"aligned", "alignedat", "gathered", "array", "tabular"}:
        fields.append("position")
    if env in {"array", "subarray", "tabular", "alignat", "alignedat", "xalignat", "xxalignat"}:
        fields.append("columns")
    for field in fields:
        if field == "position":
            end = _option_end(text, end, r"\begin")
        else:
            start = _spaces(text, end)
            if text.startswith("}", start):
                return start, "unfinished header"
            _, end = _argument(text, start)
    return end, r"\begin"


def _check_arguments(text: str, cmd: str, start: int, end: int, lo: int, hi: int) -> None:
    # A tag can contain an entire operation or sit inside a braced operand.
    # It must never become an operand itself or leave one outside the tag.
    if cmd in (r"\sqrt", r"\cfrac"):
        end = _option_end(text, end, cmd)
    for _ in range(MATH_ARGUMENTS[cmd]):
        opening, end = _argument(text, end)
        if text[opening] == "{" and opening < lo <= hi < end:
            return
    if lo < end and not (lo <= start and end <= hi):
        raise ValueError(f"cuts {cmd} from its math argument. Include the operation or edit inside braces")


def _tokens(text: str):
    """Yield active tokens and their complete source spans, without expanding macros."""
    i = 0
    while match := TOKEN.search(text, i):
        cmd, start, i = match.group(), match.start(), match.end()
        if cmd.startswith("%"):
            continue
        name = ""
        if cmd == r"\verb":
            if text.startswith("*", i):
                i += 1
            if i < len(text):
                stop = text.find(text[i], i + 1)
                i = len(text) if stop < 0 else stop + 1
        elif cmd in (r"\begin", r"\end"):
            group = _spaces(text, i)
            if text.startswith("{", group):
                try:
                    i = tex.group_end(text, group)
                except ValueError:
                    yield start, len(text), cmd, ""
                    return
                name = tex.strip_comments(text[group + 1:i - 1]).strip()
                if cmd == r"\begin" and name.rstrip("*") in VERBATIM:
                    # In literal text, even a percent sign is just a character.
                    close = re.search(r"\\end\s*\{" + re.escape(name) + r"\}", text[i:])
                    i = i + close.end() if close else len(text)
                    cmd = r"\verb"
                elif cmd == r"\begin":
                    i, cmd = _header(text, i, name)
        elif cmd in MARKERS:
            j = _spaces(text, i)
            if cmd == r"\tag" and text.startswith("*", j):
                j = _spaces(text, j + 1)
            if text.startswith("{", j):
                try:
                    i = tex.group_end(text, j)
                except ValueError:
                    i = len(text)
        elif cmd in BREAK:
            i = _option_end(text, i, cmd)
        elif cmd in PAIR:
            # The delimiter (including an invisible dot) belongs to the command.
            j = _spaces(text, i)
            symbol = CONTROL.match(text, j)
            if j < len(text) and text[j] not in "{}&$":
                i = symbol.end() if symbol else j + 1
                name = text[j:i]
        elif cmd == r"\ensuremath" or cmd in TEXT:
            j = _spaces(text, i)
            if text.startswith("{", j):
                i = j + 1
                name, cmd = cmd, "{"
        yield start, i, cmd, name


class OpenFraction(ValueError):
    """An infix fraction whose surrounding group is not part of the change."""


@dataclass(frozen=True)
class _Scope:
    close: str
    kind: str
    math: bool
    selected: bool  # The opening token belongs to the proposed change.
    start: int

    def unclosed(self, text: str) -> ValueError:
        message = f"leaves a {self.kind} without its partner"
        if not self.selected:
            line = text.count("\n", 0, self.start) + 1
            message += f" (opened on line {line})"
        return ValueError(message)


def _scope(text: str, lo: int, hi: int, math: bool = False) -> bool:
    """Validate one span and return the mode in which its tag will be read.

    Each closing token must have the same owner as its own opening token.
    Counting unmatched tokens at the two cuts would miss a passage running
    from the inside of one pair to the inside of another.
    """
    stack = [_Scope("", "passage", math, False, -1)]
    groups = []
    mode = None
    tokens = _tokens(text)
    for start, end, cmd, name in tokens:
        # A blank line ends math in the preceding paragraph. Never use it
        # to supply a missing partner for a passage inside that math.
        if cmd.startswith("\n"):
            while len(stack) > 1 and stack[-1].math and stack[-1].close != "}" and stack[-1].kind != "LaTeX environment":
                opener = stack.pop()
                if opener.start < hi and lo < end:
                    raise opener.unclosed(text)
            continue
        parent = stack[-1]
        if mode is None and start >= lo:
            mode = parent.math
        # An alias can supply the rest of its header when used. Leave the
        # closing brace for its group and protect the argument slot itself.
        if cmd == "unfinished header":
            if not groups or (start < hi and lo <= end):
                raise ValueError("leaves a command without its required argument")
            continue
        if start >= hi and not any(frame.math or frame.selected for frame in stack[1:]):
            break

        selected = lo <= start < hi
        if cmd == "$" and parent.close != "$" and text.startswith("$$", start):
            _, end, _, _ = next(tokens)
            cmd = "$$"
        if parent.math and start < hi and cmd in MATH_ARGUMENTS:
            _check_arguments(text, cmd, start, end, lo, hi)
        if start < lo < end or start < hi < end:
            if cmd in BREAK:
                raise ValueError("cuts a line or row break or its spacing")
            if cmd in PAIR:
                raise ValueError("cuts a math delimiter from its command or partner")
            raise ValueError("cuts a LaTeX command or math boundary")

        # Math styles are typeset repeatedly. Keep equation numbering and
        # writes to the auxiliary file outside the repeated arguments.
        if cmd in MARKERS and selected and any(frame.math for frame in stack):
            raise ValueError(f"includes {cmd}, which must stay outside a math change")
        if cmd in (r"\verb", r"\par"):
            if selected:
                raise ValueError("contains verbatim text or a paragraph break")
        elif cmd in BREAK or cmd == "&":
            # Only a complete inner block owns its row and cell separators.
            # TeX ignores an alignment tab at a deeper brace level.
            if selected and not (parent.selected and parent.kind == "inner math block"):
                if cmd != "&":
                    raise ValueError("contains a line or row break or its spacing")
                if not (parent.selected and parent.close == "}"):
                    raise ValueError("crosses a table or alignment boundary")
        elif cmd in INFIX:
            # An infix fraction extends to the limits of its enclosing group.
            if selected and not parent.selected:
                raise OpenFraction(f"holds {cmd} without its enclosing group. Put the whole fraction in braces. "
                                   "For an existing fraction include the whole inline formula or group, "
                                   "including any command or script that owns it")
        elif cmd == r"\middle":
            if selected and not (name and parent.selected and parent.close == r"\right"):
                raise ValueError("separates a middle math delimiter from its partners")
        elif cmd == r"\left":
            if selected and not name:
                raise ValueError("leaves a math delimiter without its symbol or partner")
            stack.append(_Scope(r"\right", "math delimiter pair", parent.math, selected, start))
        elif cmd == "{":
            # A braced \text argument switches back to prose within a formula.
            inside = parent.math if not name else name == r"\ensuremath"
            stack.append(_Scope("}", "brace group", inside, selected, start))
            groups.append(len(stack))
        elif cmd == r"\begin":
            env = name.rstrip("*")
            inner = env in INNER and parent.math
            if selected and not inner:
                raise ValueError(r"contains an outer \begin or \end boundary")
            if env in INNER or env in OUTER:
                kind = "inner math block" if inner else "math environment"
                stack.append(_Scope(r"\end{" + name + "}", kind, True, selected, start))
            elif name:
                stack.append(_Scope(r"\end{" + name + "}", "LaTeX environment", parent.math, selected, start))
        elif cmd in DELIMITERS and cmd != parent.close:
            if selected and (parent.math or cmd in ("$$", r"\[")):
                raise ValueError("crosses a math boundary or includes a whole display")
            stack.append(_Scope(DELIMITERS[cmd], "math span", True, selected, start))
        elif cmd in ("}", r"\right", r"\end", r"\)", r"\]", "$", "$$"):
            # A brace or \end closes its own group, including any math opened
            # within it. An unpaired opener still makes a change in its scope unsafe.
            close = r"\end{" + name + "}" if cmd == r"\end" else cmd
            depth = len(stack)
            if cmd == "}" and groups:
                depth = groups.pop()
            elif cmd == r"\end":
                inside = range(groups[-1] if groups else 1, depth)
                depth = next((i + 1 for i in reversed(inside) if stack[i].close == close), depth)
            if depth < len(stack):
                while len(stack) > depth:
                    opener = stack.pop()
                    if opener.start < hi and lo <= start:
                        raise opener.unclosed(text)
                parent = stack[-1]
            if close != parent.close:
                if selected or parent.selected:
                    if cmd == r"\end":
                        raise ValueError(r"contains an unmatched \begin or \end of an environment")
                    raise ValueError("contains a math or group boundary without its partner")
                continue
            if parent.selected != selected or (selected and cmd == r"\right" and not name):
                if cmd == r"\end":
                    raise ValueError(rf"separates the \begin and \end of one {parent.kind}")
                raise ValueError(f"cuts a {parent.kind}, leaving one side without its partner")
            stack.pop()

    for frame in stack[1:]:
        if frame.selected or frame.math:
            raise frame.unclosed(text)
    return math if mode is None else mode


def fraction_problem(new: str) -> str | None:
    """Check the new side of a standing tag. Only apply checks both sides in their original context."""
    if not any(token.group() in INFIX for token in TOKEN.finditer(new)):
        return None
    # An old proposal can have been written in prose or in math. Only the
    # fraction's ownership matters here, not a fresh verdict on the passage.
    for math in (False, True):
        try:
            _scope(new, 0, len(new), math)
        except OpenFraction as error:
            return f"Accept would change the fraction. The new text {error}."
        except ValueError:
            continue
    return None


def require_span(where: str, path: str, source: str, start: int, end: int, old: str, new: str) -> None:
    """Check both proposed arguments in the original context, even on supersession."""
    label = "passage"
    try:
        math = _scope(source, start, end)
        for label, body in (("old text", old), ("new text", new)):
            _scope(body, 0, len(body), math)
    except ValueError as error:
        line = source.count("\n", 0, start) + 1
        advice = ("If a display or a cell cannot be included, reply to the author for a manual edit."
                  if isinstance(error, OpenFraction) else
                  "Choose a smaller passage within one cell or line, or answer the note with a reply.")
        raise UsageError(f"{where} in {path} at line {line} cannot be tracked. The {label} {error}. {advice}") from None
