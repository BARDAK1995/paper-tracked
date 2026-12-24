"""Find the source passage of a note from the PDF text it marks, without SyncTeX.

The page stores the marked text (the quote) and about 200 characters of PDF
text before and after it. Both the PDF text and the LaTeX source are folded
to plain lowercase letters, and each source letter keeps its position in its
file. The marked letters are searched in the source letters. When they occur
more than once, the place whose neighbouring letters agree with the stored
context over the longest run wins. A tie, or no place at all, is returned as
a question, and the agent then reads the passage and places the note.
"""
import re
import unicodedata
from pathlib import Path

from . import UsageError
from . import record, tex

# Commands whose brace arguments print nothing, with the number of those arguments.
SILENT = {
    "cite": 1, "citep": 1, "citet": 1, "citealp": 1, "citealt": 1, "citeauthor": 1, "citeyear": 1,
    "citenum": 1, "nocite": 1, "Cite": 1, "textcite": 1, "parencite": 1, "autocite": 1, "footcite": 1,
    "ref": 1, "eqref": 1, "autoref": 1, "cref": 1, "Cref": 1, "pageref": 1, "nameref": 1, "label": 1,
    "includegraphics": 1, "input": 1, "include": 1, "bibliography": 1, "bibliographystyle": 1,
    "addbibresource": 1, "url": 1, "href": 1, "hspace": 1, "vspace": 1, "color": 1, "textcolor": 1,
    "colorbox": 1, "definecolor": 3, "setlength": 2, "addtolength": 2, "chg": 1, "begin": 1, "end": 1,
    "newcommand": 2, "renewcommand": 2, "providecommand": 2, "usepackage": 1, "documentclass": 1,
    "graphicspath": 1, "rule": 2, "raisebox": 1, "phantom": 1, "hphantom": 1, "vphantom": 1,
    "thispagestyle": 1, "pagestyle": 1, "setcounter": 2, "addcontentsline": 3, "resizebox": 2,
    "scalebox": 1, "multicolumn": 2, "multirow": 2, "captionsetup": 1, "bibitem": 1,
    # siunitx prints the digits of a number, never the letter of its exponent.
    "SI": 1, "qty": 1, "num": 1, "SIrange": 2, "numrange": 2,
}
SPEC_ARGS = {"tabular": 1, "tabular*": 2, "tabularx": 2, "array": 1, "longtable": 1,
             "minipage": 1, "subfigure": 1, "wrapfigure": 2}
OPERATORS = {"sin", "cos", "tan", "exp", "log", "ln", "max", "min", "lim", "sup", "inf", "det",
             "arg", "dim", "ker", "sinh", "cosh", "tanh", "arctan", "Re", "Im"}
UNITS = {"kilo": "k", "mega": "M", "giga": "G", "milli": "m", "centi": "c", "nano": "n", "micro": "",
         "hertz": "Hz", "meter": "m", "metre": "m", "second": "s", "pascal": "Pa", "kelvin": "K",
         "kilogram": "kg", "gram": "g", "joule": "J", "watt": "W", "newton": "N", "mole": "mol",
         "bar": "bar", "torr": "Torr", "percent": "", "degree": "", "radian": "rad",
         "electronvolt": "eV", "atm": "atm", "minute": "min", "hour": "h", "liter": "L",
         "litre": "L", "volt": "V", "ampere": "A", "per": "", "squared": "", "cubed": ""}
SKIPPED_ENVIRONMENTS = ("comment",)
NEW_COMMAND = re.compile(r"\\(?:newcommand|renewcommand|providecommand)\*?\s*\{\\([A-Za-z]+)\}\s*\{([^{}]*)\}")
INPUT = re.compile(r"\\(?:input|include)\s*\{([^{}]+)\}")
IF_OR_FI = re.compile(r"\\(if[a-zA-Z@]*|fi)(?![a-zA-Z@])")


def fold(ch: str) -> str:
    """A character as the lowercase ASCII letters it reads as, or '' when none."""
    s = unicodedata.normalize("NFKC", ch)
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return "".join(c for c in s.lower() if "a" <= c <= "z")


def letters(text: str) -> str:
    return "".join(fold(c) for c in text)


def zero_argument_macros(main_text: str) -> dict[str, str]:
    """The paper's macros that take no argument and whose body has no braces."""
    return {m.group(1): m.group(2) for m in NEW_COMMAND.finditer(tex.strip_comments(main_text))}


def _skip_space(s: str, i: int) -> int:
    while i < len(s) and s[i] in " \t\n\r":
        i += 1
    return i


def _skip_optional(s: str, i: int) -> int:
    while True:
        j = _skip_space(s, i)
        if j >= len(s) or s[j] != "[":
            return i
        depth, k = 0, j
        while k < len(s):
            if s[k] == "\\":
                k += 2
                continue
            if s[k] == "[":
                depth += 1
            elif s[k] == "]":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        i = k + 1


def _group_end(s: str, i: int) -> int:
    try:
        return tex.group_end(s, i)
    except ValueError:
        return len(s)


def _skip_arguments(s: str, i: int, n: int) -> int:
    for _ in range(n):
        i = _skip_optional(s, i)
        j = _skip_space(s, i)
        if j < len(s) and s[j] == "{":
            i = _group_end(s, j)
        else:
            break
    return i


def _skip_iffalse(src: str, i: int, end: int) -> int:
    depth = 1
    for m in IF_OR_FI.finditer(src, i, end):
        depth += -1 if m.group(1) == "fi" else 1
        if depth == 0:
            return m.end()
    return end


def source_letters(src: str, macros: dict | None = None, is_main: bool = False,
                   silent: dict | None = None) -> tuple[str, list[int]]:
    """The letters that a LaTeX file prints, and for each letter its position in src."""
    macros, silent = macros or {}, silent or SILENT
    out, where = [], []
    start, end = 0, len(src)
    if is_main:
        m = re.search(r"\\begin\s*\{document\}", src)
        start = m.end() if m else 0
        e = re.search(r"\\end\s*\{document\}", src)
        end = e.start() if e else end

    def emit(text, pos):
        for c in letters(text):
            out.append(c)
            where.append(pos)

    i = start
    while i < end:
        c = src[i]
        if c == "%":
            j = src.find("\n", i, end)
            i = end if j < 0 else j + 1
            continue
        if c == "\\":
            if i + 1 < end and src[i + 1].isalpha():
                j = i + 1
                while j < end and src[j].isalpha():
                    j += 1
                name = src[i + 1:j]
                if j < end and src[j] == "*":
                    j += 1
                if name == "iffalse":
                    i = _skip_iffalse(src, j, end)
                    continue
                if name == "begin":
                    k = _skip_space(src, j)
                    if k < end and src[k] == "{":
                        ke = _group_end(src, k)
                        environment = src[k + 1:ke - 1].strip()
                        if environment in SKIPPED_ENVIRONMENTS:
                            m = re.compile(r"\\end\s*\{" + re.escape(environment) + r"\}").search(src, ke, end)
                            i = m.end() if m else end
                        else:
                            i = _skip_arguments(src, ke, SPEC_ARGS.get(environment, 0))
                        continue
                if name in silent:
                    i = _skip_arguments(src, j, silent[name])
                elif name in OPERATORS:
                    emit(name, i)
                    i = j
                elif name in UNITS:
                    emit(UNITS[name], i)
                    i = j
                elif name in macros:
                    for c in source_letters(macros[name], silent=silent)[0]:
                        out.append(c)
                        where.append(i)
                    i = j
                else:
                    i = min(_skip_optional(src, j), end)
                continue
            i += 2
            continue
        emit(c, i)
        i += 1
    return "".join(out), where


def reading_order(paper: Path, main: str) -> list[tuple[str, str]]:
    """[(path, text)] of the main file and each file it reads by \\input or \\include, in reading order."""
    sources = tex.source_index(paper)
    out, seen = [], set()

    def visit(rel: str):
        path = sources.get(Path(rel))
        if path is None or path in seen:
            return
        seen.add(path)
        text = tex.read_source(path)
        out.append((path.relative_to(paper).as_posix(), text))
        for m in INPUT.finditer(tex.strip_comments(text)):
            name = m.group(1).strip()
            visit(name if name.endswith(".tex") else name + ".tex")

    visit(main)
    return out


def candidates(sources: list[tuple[str, str]], before: str, quote: str, after: str,
               silent: dict | None = None) -> dict[tuple, dict]:
    """Every place of the marked letters in the sources, keyed by (file, start, end), with its agreement.

    The agreement is the number of context letters, before and after, that
    match the source around the place without a break.
    """
    b, q, a = letters(before), letters(quote), letters(after)
    found = {}
    if not q or not sources:
        return found
    macros = zero_argument_macros(sources[0][1])
    for index, (rel, text) in enumerate(sources):
        s, where = source_letters(text, macros, index == 0, silent)
        k = s.find(q)
        while k >= 0:
            start, end = where[k], where[k + len(q) - 1] + 1
            agreement = _common_suffix(b, s[max(0, k - len(b)):k]) + _common_prefix(a, s[k + len(q):k + len(q) + len(a)])
            key = (rel, start, end)
            if key not in found or found[key]["agreement"] < agreement:
                found[key] = {"file": rel, "start": start, "end": end, "line_start": text.count("\n", 0, start) + 1,
                              "line_end": text.count("\n", 0, end) + 1, "agreement": agreement}
            k = s.find(q, k + 1)
    return found


def choose(found: dict[tuple, dict]) -> dict:
    """The place with the longest agreement, or a question when there is none or a tie."""
    if not found:
        return {"outcome": "not_found"}
    best = max(place["agreement"] for place in found.values())
    tops = [place for place in found.values() if place["agreement"] == best]
    if len(tops) > 1:
        return {"outcome": "ambiguous", "candidates": sorted(tops, key=lambda p: (p["file"], p["start"]))}
    return {"outcome": "found", **tops[0]}


def locate(paper: Path, quote: str, before: str = "", after: str = "") -> dict:
    settings = record.paper_settings(paper)
    sources = reading_order(paper, settings["main"])
    if not sources:
        raise UsageError(f"The main file {settings['main']} of the paper does not exist.")
    return choose(candidates(sources, before, quote, after))


def _common_suffix(a: str, b: str) -> int:
    n = 0
    while n < len(a) and n < len(b) and a[-1 - n] == b[-1 - n]:
        n += 1
    return n


def _common_prefix(a: str, b: str) -> int:
    n = 0
    while n < len(a) and n < len(b) and a[n] == b[n]:
        n += 1
    return n
