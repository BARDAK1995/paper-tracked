"""What the marked PDF shows is what Accept leaves.

tracked.sty sets the new text of a change between braces, and Accept takes
these braces away. A brace may go only when TeX's tokenizer reads the same
commands, characters, spaces and paragraph breaks without it, whatever is
decided about the other pending changes. So a change that passes once stays
safe through every later decision. The reader knows nothing of math,
verbatim text or macros.
"""
import itertools
import re

from . import inline, tex

BREAK = "\n\n"
START = ("new line", "", "")  # The state of the line, what the next character can join, and the gap not yet printed.
RECOVERY = ("A round replaces each change named above with apply, in the form named there, and the author decides the new "
            "change. For a longer passage, include the whole \\chg command. If no form passes, ask the author to reject the change.")
WAY_OUT = "Nothing was written. Decide the other changes separately, then run check again. " + RECOVERY
BESIDE = ("A change that stood before is named because it is not safe beside this edit. "
          "Take it into the passage of the edit, or first supersede it in the form named here.")
_ATOM = re.compile(r"%[^\r\n]*(?:\r?\n|\r)?|\r\n|\\begin[ \t]*\{[^{}\n]*\}|\\(?:[^\W\d_]+|\r\n|.)|[ \t]+|.", re.S)
_LETTER = re.compile(r"[^\W\d_]")
_ONE_SIGN = {"--", "``", "''", "$$", "^^", "?`", "!`", "<<", ">>", ",,"}  # TeX or a font makes these one sign.


def read(state: tuple, text: str) -> tuple[tuple, list[tuple]]:
    """Read text from state. Return the state after it, and for each command and character
    the gap before it, the text that it joins, the command that can read it as an option or a star, and itself."""
    line, held, gap = state
    printed = []
    for atom in _ATOM.findall(text):
        if line == "half":  # The LF after a CR that ends the piece before it.
            line = "new line"
            if atom == "\n":
                continue
        ended = "half" if atom[-1] == "\r" else "new line"
        if atom[0] == "%":
            line = ended
        elif atom[0] in " \t\r\n":
            if line == "new line" and atom[0] in "\r\n":
                held, gap = "", BREAK
            elif line == "middle":
                held, gap = held if held[:1] == "\\" else "", gap or " "
            line = ended if atom[0] in "\r\n" or line == "new line" else "skipping"
        else:
            grows = line == "name" and _LETTER.match(atom)
            option = atom in ("[", "*") and held[:1] == "\\"
            printed.append((gap, held if grows or held + atom in _ONE_SIGN else "", held if option else "", atom))
            line, gap = "name" if grows else "middle", ""
            if atom[0] == "\\":
                named = _LETTER.match(atom, 1)
                skips = {" ": "skipping", "\t": "skipping", "\r": ended, "\n": ended}
                line = "name" if named and atom[-1] != "}" else skips.get(atom[1:2], "middle")
                held = atom if named or atom == "\\\\" else ""
            elif grows:
                held += atom
            elif not (option and atom == "*"):
                held = atom
    return (line, held, gap), printed


def _cross(state: tuple, text: str, braces: bool) -> tuple[tuple, list[tuple]]:
    """Read one piece of the source. TeX is in the middle of a line after a brace, and nothing joins across it."""
    if not braces:
        return read(state, text)
    (_, _, gap), printed = read(("middle", "", state[2]), text)
    return ("middle", "", gap), printed


def _difference(marked: list, plain: list, original: list) -> tuple | None:
    """The first place that reads differently. A command may read a [ or * where the original had it read the same."""
    for i, (shown, left) in enumerate(zip(marked, plain)):
        if shown != left and not (shown[:2] == left[:2] and original[i:i + 1] and original[i][2:] == left[2:]):
            return shown, left
    return None


def _without_brace(side: str, lefts: dict, old: str, new: str, after) -> tuple | None:
    """The first place that reads differently without the brace at the start or the end of new."""
    runs = {}  # The states with the brace, without it, and with the old text.
    for left in lefts:
        (marked, shown), (bare, printed), (first, was) = _cross(left, new, True), read(left, new), read(left, old)
        shut = ("middle", "", bare[2])
        if side == "Start" and (found := _difference(shown, printed, was)):
            return found
        runs[(marked, shut, first) if side == "Start" else (shut, bare, first)] = None
    for options in after:
        # Once both readings agree, no continuation can distinguish them.
        runs = [run for run in runs if run[0] != run[1]]
        if not runs:
            break
        steps = [[_cross(state, *option) for state in run] for run in runs for option in options]
        for step in steps:
            if found := _difference(*(printed for _, printed in step)):
                return found
        runs = dict.fromkeys(tuple(state for state, _ in step) for step in steps)
    return None


def _message(side: str, new: str, shown: tuple, left: tuple) -> str:
    """Say what Accept would change, and how to write the edit instead."""
    way = f"{side} the new text with {{}}."
    if left[0] == BREAK != shown[0]:
        if not new:
            way = ("Delete a line with the line break before it, or in the first line of a paragraph with "
                   "the one after it. Where neither fits, write {} as the new text.")
        return "Accept would leave an empty line, which starts a paragraph that the marked PDF does not show. " + way
    if left[0] != shown[0]:
        taken = "into both texts instead, with a [ that follows it" if new else "into the passage instead"
        if side == "End":
            way = f"In a formula or after \\item, take the space {taken}. Elsewhere, end the new text with {{}}."
        return "Accept would drop a space that the marked PDF shows. " + way
    if left[1] != shown[1]:
        return f"Accept would join {left[1]} to the {left[3]} after it. {way}"
    return (f"Accept would let {left[2]} read the {left[3]} after it. If it should, take {left[2]} and everything "
            f"it reads into both texts. If not, {side.lower()} the new text with {{}}.")


def problems(text: str, tags: list) -> dict[str, str]:
    """The pending changes of one file that cannot be accepted safely, each with its reason."""
    pieces, changes, cursor = [], [], 0  # A piece is a line of fixed text, or a change in each state that it can have.
    for tag in (*(tag for tag in tags if not tag.commented), None):
        end = tag.start if tag else len(text)
        pieces += [[(line, False)] for line in re.findall(r"[^\n]*\n|[^\n]+", text[cursor:end])]
        if tag:
            changes.append((tag.id, len(pieces), tag.old, tag.new))
            pieces.append([(tag.new, True), (tag.new, False), (tag.old, False)])
            cursor = tag.end
    pieces.append([(".", False)])  # The end of the file counts as text, so a gap in front of it is compared as well.
    if not changes:
        return {}
    found = {}
    for ident, _, _, new in changes:
        if problem := inline.fraction_problem(new):
            found[ident] = problem
    for states, when in ((1, ""), (3, "Once a change beside it is decided, ")):
        lefts = [{START: None}]
        for options in pieces:
            lefts.append(dict.fromkeys(_cross(left, *option)[0] for left in lefts[-1] for option in options[:states]))
        for (ident, i, old, new), side in itertools.product(changes, ("Start", "End")):
            after = (options[:states] for options in itertools.islice(pieces, i + 1, None))
            if ident not in found and (place := _without_brace(side, lefts[i], old, new, after)):
                found[ident] = when + _message(side, new, *place)
    return {ident: found[ident] for ident, *_ in changes if ident in found}


def report(text: str, tags: list, found: dict[str, str], source: str, names: dict[str, str] | None = None) -> list[str]:
    """One line per refused change, with its place. The edits of a refused batch stand in no line."""
    if names is not None:
        return [f"{names.get(ident, ident)} in {source}. {found[ident]}" for ident in found]
    line = {tag.id: tex.line_number(text, tag.start) for tag in tags if tag.id in found}
    return [f"{ident} in {source} at line {line[ident]}. {found[ident]}" for ident in found]
