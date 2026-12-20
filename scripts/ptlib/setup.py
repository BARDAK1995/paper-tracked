"""Make a LaTeX paper ready for tracked rounds.

Setup writes the paper's settings and its style rules file into
.papertracked/, copies the package tracked.sty beside the main file, and
loads it in the main file with one line before \\begin{document}. It also
keeps a copy of the page in .papertracked/, where the publishing tool can
read it, and tells git to ignore that copy and the round's work files.
"""
import json
import re
from pathlib import Path

from . import PLUGIN_ROOT, UsageError
from . import page, record, tex

LOAD_LINE = "\\usepackage{tracked}"
LOADS_TRACKED = re.compile(r"\\usepackage\s*\{\s*tracked\s*\}")
BEGIN_DOCUMENT = re.compile(r"^[ \t]*\\begin\s*\{document\}", re.MULTILINE)
STYLE_TEMPLATE = """# Style rules

The writer agent reads this file before it rewrites a passage of the paper. Write the style rules of this paper here as plain sentences.

## Patterns

Each line of this section holds one pattern and the reason for it, in the form shown in the comment below. A pattern is a regular expression in backticks, matched without regard to case. Each round lists every change whose new text matches a pattern. The plugin ships no patterns.

<!-- - `in order to` Write "to". -->
"""
IGNORED = "work/\npage.html\n"


def setup(paper: Path, name: str, main: str, build: str, commit_rounds: bool) -> dict:
    folder = paper / ".papertracked"
    if (folder / "paper.json").exists():
        raise UsageError(f"{paper} is already set up. Its settings are in {folder / 'paper.json'}.")
    if not record.PAPER_NAME.match(name):
        raise UsageError(f"The short name {name!r} must start with a letter or digit and hold only letters, digits, '.', '_' and '-'.")
    main_path = paper / main
    if main_path.suffix != ".tex" or not main_path.is_file():
        raise UsageError(f"The main file {main} is not a .tex file in {paper}.")
    if not build.strip():
        raise UsageError("Setup needs the build command of the paper, such as latexmk -pdf.")
    source = tex.read_source(main_path)
    # A match at the start of a line cannot stand inside a comment, so the source is searched as it is.
    begin = BEGIN_DOCUMENT.search(source)
    if not begin:
        raise UsageError(f"{main} has no \\begin{{document}}, so it is not the main file.")
    macros = main_path.parent / "tracked.sty"
    if macros.exists() and macros.read_bytes() != (PLUGIN_ROOT / "tex" / "tracked.sty").read_bytes():
        raise UsageError(f"{macros.relative_to(paper).as_posix()} already exists and is not the file of this plugin. "
                         "Setup would replace it. Rename or remove it, then run setup again.")
    written = []
    if not LOADS_TRACKED.search(tex.strip_comments(source[:begin.start()])):
        newline = "\r\n" if "\r\n" in source else "\n"
        tex.write_source(main_path, source[:begin.start()] + LOAD_LINE + newline + source[begin.start():])
        written.append(main)
    if not macros.exists():
        # Mode x never replaces a file, also one made since the check above.
        with open(macros, "xb") as out:
            out.write((PLUGIN_ROOT / "tex" / "tracked.sty").read_bytes())
        written.append(macros.relative_to(paper).as_posix())
    (folder / "record").mkdir(parents=True, exist_ok=True)
    if not (folder / "style.md").exists():
        (folder / "style.md").write_text(STYLE_TEMPLATE, encoding="utf-8", newline="\n")
        written.append(".papertracked/style.md")
    (folder / ".gitignore").write_text(IGNORED, encoding="utf-8", newline="\n")
    page.stage(paper)
    settings = {"record_format": record.RECORD_FORMAT, "paper": name, "main": Path(main).as_posix(), "build": build.strip(),
                "commit_rounds": commit_rounds}
    (folder / "paper.json").write_text(json.dumps(settings, indent=1) + "\n", encoding="utf-8", newline="\n")
    written += [".papertracked/.gitignore", ".papertracked/page.html", ".papertracked/paper.json"]
    return {"settings": settings, "written": written}
