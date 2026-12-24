"""Make a LaTeX paper ready for tracked rounds.

Setup writes the paper's settings and its style rules file into
.papertracked/, copies the package tracked.sty beside the main file, and
loads it in the main file with one line before \\begin{document}. The desk's
local files and the round's work files stay out of Git.
"""
import json
import re
import secrets
from pathlib import Path

from . import UsageError, local_path, write_file
from . import macros, record, storage, tex

LOAD_LINE = "\\usepackage{tracked}"
LOADS_TRACKED = re.compile(r"\\usepackage\s*\{\s*tracked\s*\}")
BEGIN_DOCUMENT = re.compile(r"^[ \t]*\\begin\s*\{document\}", re.MULTILINE)
STYLE_TEMPLATE = """# Style rules

Write the style rules of this paper here as plain sentences. A writing assistant reads them before proposing changes.

## Patterns

Each line of this section holds one pattern and the reason for it, in the form shown in the comment below. A pattern is a regular expression in backticks, matched without regard to case. The style command lists each proposed change whose new text matches a pattern. PaperTracked ships no patterns.

<!-- - `in order to` Write "to". -->
"""


def setup(paper: Path, name: str, main: str, build: str, commit_rounds: bool, *, desk: str = "local") -> dict:
    if desk not in ("local", "hosted"):
        raise UsageError("Choose the hosted or local desk before setup.")
    folder = local_path(paper, Path(".papertracked/record")).parent
    for filename in ("paper.json", "style.md", ".gitignore", "page.html", "desk", "pdfs"):
        local_path(paper, Path(".papertracked") / filename)
    if (folder / "paper.json").exists():
        raise UsageError(f"{paper} is already set up. Its settings are in {folder / 'paper.json'}.")
    if (folder / "desk").exists() or (folder / "pdfs").exists() or any((folder / "record").glob("*.jsonl")):
        raise UsageError("This paper already has desk data or history. Restore its original paper.json before continuing.")
    if not record.PAPER_NAME.fullmatch(name):
        raise UsageError(f"The short name {name!r} must start with a letter or digit and hold only letters, digits, '.', '_' and '-'.")
    main_path = macros.main_file(paper, main)
    if not build.strip():
        raise UsageError("Setup needs the build command of the paper, such as latexmk -pdf.")
    source = tex.read_source(main_path)
    for path in tex.source_files(paper):
        if path != main_path:
            tex.read_source(path)
    # A match at the start of a line cannot stand inside a comment, so the source is searched as it is.
    begin = BEGIN_DOCUMENT.search(source)
    if not begin:
        raise UsageError(f"{main} has no \\begin{{document}}, so it is not the main file.")
    target = main_path.with_name("tracked.sty")
    existing = macros.read_copy(paper, target)
    shipped = macros.SHIPPED.read_bytes()
    if existing is not None and macros.release_digest(existing) != macros.release_digest(shipped):
        raise UsageError(f"{target.relative_to(paper).as_posix()} already exists and differs from the copy "
                         "included with PaperTracked. Review the existing macros before running setup again.")
    ignore = folder / ".gitignore"
    existing_ignore = macros.read_copy(paper, ignore)
    rules = storage.ignore_rules(existing_ignore, desk)
    written = []
    if not LOADS_TRACKED.search(tex.strip_comments(source[:begin.start()])):
        newline = "\r\n" if "\r\n" in source else "\n"
        tex.write_source(main_path, source[:begin.start()] + LOAD_LINE + newline + source[begin.start():], original=source)
        written.append(main)
    if existing is None:
        # Mode x never replaces a file, also one made since the check above.
        with open(target, "xb") as out:
            out.write(shipped)
        written.append(target.relative_to(paper).as_posix())
    (folder / "record").mkdir(parents=True, exist_ok=True)
    if not (folder / "style.md").exists():
        write_file(folder / "style.md", STYLE_TEMPLATE.encode("utf-8"))
        written.append(".papertracked/style.md")
    if rules != existing_ignore:
        write_file(ignore, rules, expected=existing_ignore)
    settings = {"record_format": record.RECORD_FORMAT, "paper": name, "main": Path(main).as_posix(),
                "build": build.strip(), "commit_rounds": commit_rounds, "desk": {"kind": desk}}
    if desk == "local":
        settings["desk"]["id"] = secrets.token_hex(16)
    with (folder / "paper.json").open("x", encoding="utf-8", newline="\n") as out:
        out.write(json.dumps(settings, indent=1) + "\n")
    written += [".papertracked/.gitignore", ".papertracked/paper.json"]
    return {"settings": settings, "written": written}
