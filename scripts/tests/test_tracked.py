"""The packaged tracked.sty under pdfLaTeX with BibTeX and under LuaLaTeX with Biber.

Each build runs the example paper with six changes through latexmk. The
changes cover a citation with and without an optional argument, inline math
in both forms, an emphasis, a percent sign, a tie, an insertion and a
deletion, and two tags on one line.
"""
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import REPO  # noqa: E402
from isolated import environment  # noqa: E402
from papertracked import UsageError, apply, decide, setup, version  # noqa: E402

EXAMPLE = REPO / "example"

LOAD = ("\\usepackage{natbib}\n", "\\usepackage{natbib}\n\\usepackage{tracked}\n")
CHANGES = [
    ("governs this process\n\\citep{fourier1822}.",
     "governs \\chg{C1}{this process\n\\citep{fourier1822}}{heat flow in solids \\citep{fourier1822}}."),
    ("With fixed end temperatures $T_0$ at $x=0$",
     "\\chg{C2}{With fixed end temperatures $T_0$ at $x=0$}{When the ends are held at $T_0$ at $x=0$}"),
    ("states the law and its steady solution,",
     "states the law\\chg{C3}{}{ of heat conduction} and its \\chg{C5}{steady}{stationary} solution,"),
    ("treat the general case and many other\ngeometries.",
     "treat the general case\\chg{C4}{ and many other\ngeometries}{}."),
    ("The linear profile holds only",
     "\\chg{C6}{A \\emph{very} rough rule, see \\citep[p.~3]{carslaw1959}, with $\\alpha$ "
     "and \\(x\\) at 5\\%~or so.}{} The linear profile holds only"),
]
TAGS = ["C1", "C2", "C3", "C4", "C5", "C6"]
BIBER = [("\\usepackage{natbib}", "\\usepackage[backend=biber,style=authoryear,natbib=true]{biblatex}\n"
          "\\addbibresource{refs.bib}"),
         ("\\bibliographystyle{plainnat}\n\\bibliography{refs}", "\\printbibliography")]
NO_TAGS = ("\\usepackage{tracked}\n", "\\usepackage{tracked}\n\\renewcommand{\\chgmark}[1]{}\n")
WARNING = "Package tracked Warning: Change tags may have moved."
# \pair sets a change with old and new text, and the same two parts as two changes, which have no gap, and
# adds to the GAPS line their width difference less the expected gap #3, in the font of the pair. The LINES
# line gives the lines of two changes set in a 1pt column, where any place to break a line is taken. The
# boxes are allocated, because ulem sets a box register of its own globally inside \chg.
GAPS = ("\\documentclass{article}\n\\usepackage{tracked}\n\\newbox\\one\\newbox\\two\\def\\gaps{}\n"
        "\\def\\pair#1#2#3{\\setbox\\one\\hbox{#1}\\setbox\\two\\hbox{#2}"
        "\\xdef\\gaps{\\gaps\\space\\the\\dimexpr\\wd\\one-\\wd\\two-#3\\relax}}\n\\begin{document}\n"
        "\\pair{\\chg{C1}{steady}{stationary}}{\\chg{C1}{steady}{}\\chg{C2}{}{stationary}}{0.25em}\n"
        "\\pair{\\chg{C3}{and}{ or}}{\\chg{C3}{and}{}\\chg{C4}{}{ or}}{0pt}\n"
        "{\\Large\\pair{\\chg{C5}{a}{b}}{\\chg{C5}{a}{}\\chg{C6}{}{b}}{0.25em}}\n"
        "\\pair{\\chg{C7}{and }{or}}{\\chg{C7}{and }{}\\chg{C8}{}{or}}{0pt}\n"
        "\\pair{\\chg{C10}{Fig.~}{Figure}}{\\chg{C10}{Fig.~}{}\\chg{C11}{}{Figure}}{0pt}\n"
        "\\pair{\\chg{C12}{see}{~Figure}}{\\chg{C12}{see}{}\\chg{C13}{}{~Figure}}{0pt}\n"
        "\\pair{\\chg{C14}{et al.\\ }{who}}{\\chg{C14}{et al.\\ }{}\\chg{C15}{}{who}}{0pt}\n"
        "\\pair{\\chg{C16}{old }{\\ifmmode x\\else y\\fi z}}{\\chg{C16}{old }{}\\chg{C17}{}{yz}}{0pt}\n"
        "\\typeout{GAPS\\gaps}\n"
        "\\setbox\\one\\vbox{\\hsize=1pt\\hfuzz=\\maxdimen\\hbadness=10000\\noindent\\chg{C9}{xx}{yy}\\par"
        "\\xdef\\gaplines{\\the\\prevgraf}}\n"
        "\\setbox\\one\\vbox{\\hsize=1pt\\hfuzz=\\maxdimen\\hbadness=10000\\noindent\\chg{C18}{xx}{\\quad yy}\\par"
        "\\xdef\\gaplines{\\gaplines\\space\\the\\prevgraf}}\\typeout{LINES \\gaplines}\n"
        "Text.\n\\end{document}\n")
# A caption and a heading with changes, in a paper with a list of figures and running heads.
COPIED = ("\\documentclass{article}\n\\usepackage{tracked}\n\\pagestyle{headings}\n\\begin{document}\n\\listoffigures\n"
          "\\section{\\chg{C8}{Heat}{The heat} equation}\n" + "Text of the section. " * 400 + "\n"
          "\\begin{figure}[h]\\centering\\rule{2cm}{1cm}\n"
          "\\caption{\\chg{C7}{Temperature}{Steady temperature} along the rod.}\n\\end{figure}\n\\end{document}\n")
# Writes one line to the log for each tag drawn on a page.
DRAWN = ("\\makeatletter\\let\\drawtag\\chg@draw\n"
         "\\def\\chg@draw#1#2#3{\\@ifundefined{chg@seen@\\string#1@#2}{}"
         "{\\typeout{DRAWN #2 \\the\\ReadonlyShipoutCounter}}\\drawtag{#1}{#2}{#3}}\\makeatother\n")
# A heading that \nameref sets again in the text, on a later page and on an earlier one.
NAMED = ("\\documentclass{article}\n\\usepackage{hyperref}\n\\usepackage{tracked}\n" + DRAWN +
         "\\begin{document}\n\\tableofcontents\nSee \\nameref{later}.\n\\newpage\n"
         "\\section{Heat \\chg{C1}{flow}{conduction} equation}\\label{sec}\nText.\n"
         "\\newpage\nSee \\nameref{sec}.\n\\newpage\n"
         "\\section{Wall \\chg{C2}{flow}{flux}}\\label{later}\nText.\n\\end{document}\n")
# A heading and a running head in lower case, after a contents list.
LOWER = ("\\documentclass{article}\n\\usepackage{titlesec}\n\\usepackage{tracked}\n\\pagestyle{headings}\n" + DRAWN +
         "\\titleformat{\\section}{\\scshape}{\\thesection}{1em}{\\MakeLowercase}\n"
         "\\renewcommand\\sectionmark[1]{\\markright{\\MakeLowercase{#1}}}\n\\begin{document}\n\\tableofcontents\n"
         "\\newpage\n\\section{Heat \\chg{C1}{Flow}{Conduction}}\nText.\n\\newpage\nText.\n\\end{document}\n")
# The caption package changes \label in a caption, and the list of figures on page 1 comes before the caption.
CAPTIONED = ("\\documentclass{article}\n\\usepackage{caption}\n\\usepackage{tracked}\n\\pagestyle{headings}\n" + DRAWN +
             "\\begin{document}\n\\listoffigures\n\\newpage\n\\begin{figure}[h]\\rule{1cm}{1cm}\n"
             "\\caption{\\chg{C1}{Wall}{Surface} flux.}\n\\end{figure}\n\\end{document}\n")
# amsart defines \@starttoc with two arguments, where the kernel has one.
AMSART = ("\\documentclass{amsart}\n\\usepackage{tracked}\n" + DRAWN + "\\begin{document}\n\\title{A note}\n\\maketitle\n"
          "\\tableofcontents\n\\section{Heat \\chg{C1}{flow}{conduction} equation}\nText.\n\\end{document}\n")
# Text that LaTeX expands before it sets it, and that is no copy. The heading comes after a contents list.
EXPANDED = ("\\documentclass{article}\n\\usepackage{textcase,titlesec}\n\\usepackage{tracked}\n" + DRAWN +
            "\\titleformat{\\section}{\\bfseries}{\\thesection}{1em}{\\MakeTextUppercase}\n\\begin{document}\n"
            "\\title{A note\\thanks{Paid by \\chg{C1}{x}{y}.}}\\author{B}\\maketitle\n\\tableofcontents\n\\newpage\n"
            "\\section{Heat \\chg{C2}{flow}{conduction} equation}\nText.\n\\end{document}\n")
# A change only in a short title, which is set in the contents list on page 2 and in the running head of page 4.
SHORT = ("\\documentclass{article}\n\\usepackage{tracked}\n\\pagestyle{headings}\n" + DRAWN + "\\begin{document}\nText.\n"
         "\\newpage\n\\tableofcontents\n\\newpage\n\\section[Short \\chg{C1}{a}{b}]{Long}\nText.\n"
         "\\newpage\nText.\n\\end{document}\n")
# A change in a heading of a paper that loads hyperref, which copies the heading into the PDF outline.
BOOKMARKED = ("\\documentclass{article}\n\\usepackage{hyperref}\n\\usepackage{tracked}\n"
              "\\hypersetup{pdftitle={On \\chg{C3}{heat}{mass} transfer}}\n\\begin{document}\n\\tableofcontents\n"
              "\\section{Heat \\chg{C1}{flow}{conduction} equation}\nText.\n"
              "\\section{Pure \\chg{C2}{removed}{} deletion}\nText.\n\\end{document}\n")


def replace_once(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"{old!r} occurs {text.count(old)} times"
    return text.replace(old, new)


def tagged_source(biber: bool, tags: bool = True) -> str:
    text = (EXAMPLE / "main.tex").read_text(encoding="utf-8")
    for old, new in [LOAD, *CHANGES, *(BIBER if biber else []), *([] if tags else [NO_TAGS])]:
        text = replace_once(text, old, new)
    return text


def tools(*names):
    return all(shutil.which(n) for n in names)


@unittest.skipUnless(tools("pdflatex", "pdftotext"), "pdflatex and pdftotext are required")
class CommandUnits(unittest.TestCase):
    """TeX must typeset the original words inside a change, including argument spaces."""

    CASES = (
        (r"caf\'e", "café"),
        (r"\citet*{key}", "Lee, Kim, and Park (2020)"),
        (r"caf\'{e}", "café"),
        (r"\citet{key}", "Lee et al. (2020)"),
        (r"\citet {key}", "Lee et al. (2020)"),
        (r"\emph {two words}", "two words"),
        (r"\textbf{red} \emph{blue}", "red blue"),
        (r"\citet[sec. 2] {key}", "Lee et al. (2020, sec. 2)"),
        (r"\citet* {key}", "Lee, Kim, and Park (2020)"),
        (r"\emph x", "x"),
        (r"\emph{very} clear", "very clear"),
        (r"\textbf{red}\emph{blue}", "redblue"),
        (r"\pair{A} {B}", "A and B"),
        (r"\pair{A}{B}", "A and B"),
        (r"\textbf{red} $x$ and \(y\)", "red x and y"),
        (r"\emph{rod} [short]", "rod [short]"),
        (r"\emph{red} {blue} {green} text", "red blue green text"),
        (r"\textbf{red} {blue} \emph{green}", "red blue green"),
    )
    PAPER = r"""\documentclass{article}
\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage{natbib}
\newcommand{\pair}[2]{#1 and #2}
\begin{document}
Start PASSAGE finish.
\begin{thebibliography}{1}
\bibitem[Lee et~al.(2020)Lee, Kim, and Park]{key}
Lee, Kim, and Park. Synthetic example. 2020.
\end{thebibliography}
\end{document}
"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pt-command-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = environment(self.root / "profile")

    def paper(self, name, passage):
        p = self.root / name
        p.mkdir()
        (p / "main.tex").write_bytes(self.PAPER.replace("PASSAGE", passage).encode())
        setup.setup(p, "heat", "main.tex", "pdflatex main.tex", False)
        return p

    def compile(self, p, *, failure=False):
        for name in ("main.pdf", "main.log"):
            (p / name).unlink(missing_ok=True)
        for run in range(3):
            done = subprocess.run(["pdflatex", "-no-shell-escape", "-halt-on-error", "-file-line-error",
                                   "-interaction=nonstopmode", "main.tex"], cwd=p, env=self.env,
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
            log = (p / "main.log").read_text(encoding="utf-8", errors="replace")
            if failure:
                self.assertNotEqual(done.returncode, 0)
                self.assertIn("Undefined control sequence", log)
                with self.assertRaises(UsageError):
                    version.version(p, exit_code=done.returncode)
                return
            self.assertEqual(done.returncode, 0, done.stdout[-1200:])
            if run >= 1 and WARNING not in log:
                break
        self.assertNotIn(WARNING, log)
        self.assertNotIn("undefined citations", log)
        self.assertNotIn("Overfull \\hbox", log)
        self.assertEqual(version.version(p, exit_code=done.returncode)["pages"], 1)
        data = subprocess.run(["pdftotext", "-enc", "UTF-8", "-layout", "main.pdf", "-"], cwd=p,
                              env=self.env, capture_output=True, timeout=20, check=True)
        text, heading, _ = data.stdout.decode("utf-8").partition("References")
        self.assertTrue(heading)
        return " ".join(text.split())

    def test_original_tracked_and_rejected_text_and_settled_markers(self):
        self.check_passages(self.CASES)

    def test_a_literal_half_open_interval_is_not_an_optional_argument(self):
        self.check_passages(((r"\textbf{range} [0,1)", "range [0,1)"),))

    def check_passages(self, cases):
        for i, (old, words) in enumerate(cases):
            with self.subTest(old=old):
                p = self.paper(str(i), old)
                original = (p / "main.tex").read_bytes()
                self.assertEqual(self.compile(p), f"Start {words} finish.")
                apply.apply(p, [{"file": "main.tex", "old": old, "new": "replacement", "why": "Clarify."}])
                text = self.compile(p)
                self.assertEqual(text.count("C1"), 1)
                self.assertEqual(" ".join(text.replace("C1", "").split()), f"Start {words} replacement finish.")
                aux = (p / "main.aux").read_text(encoding="utf-8")
                self.assertEqual(re.findall(r"^\\chg@pos\{\d+\}\{(C\d+)\}\{-?\d+\}$", aux, re.M), ["C1"])
                if old in (r"caf\'e", r"\citet*{key}"):
                    accepted = self.root / f"accepted-{i}"
                    shutil.copytree(p, accepted)
                    decide.decide(accepted, [{"change": "C1", "decision": "accepted", "via": "chat"}], "Author")
                    self.assertEqual((accepted / "main.tex").read_bytes(), original.replace(old.encode(), b"replacement"))
                    self.assertEqual(self.compile(accepted), "Start replacement finish.")
                decide.decide(p, [{"change": "C1", "decision": "rejected", "via": "chat"}], "Author")
                self.assertEqual((p / "main.tex").read_bytes(), original)
                self.assertEqual(self.compile(p), f"Start {words} finish.")

    def test_superseding_a_bad_replacement_cannot_repair_a_bad_original(self):
        bad = r"\unknownSyntheticCommand{broken}"
        for name, old, new in (("new", "clear", bad), ("old", bad, "clear")):
            with self.subTest(side=name):
                p = self.paper(name, old)
                apply.apply(p, [{"file": "main.tex", "old": old, "new": new, "why": "First edit."}])
                self.compile(p, failure=True)
                apply.apply(p, [{"file": "main.tex", "replaces": "C1", "new": "fixed", "why": "Try again."}])
                self.assertIn(r"\chg{C2}{" + old + "}{fixed}", (p / "main.tex").read_text(encoding="utf-8"))
                self.assertEqual(decide.check(p), {"pending": ["C2"], "problems": []})
                if name == "old":
                    self.compile(p, failure=True)
                else:
                    self.assertEqual(self.compile(p), "Start clear fixed finish. C2")


class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pt-tracked-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def folder(self, name: str, source: str) -> Path:
        folder = self.tmp / name
        folder.mkdir()
        shutil.copy(EXAMPLE / "refs.bib", folder)
        shutil.copy(REPO / "src" / "papertracked" / "tex" / "tracked.sty", folder)
        (folder / "main.tex").write_text(source, encoding="utf-8", newline="\n")
        return folder

    def run_tex(self, folder: Path, *command) -> str:
        subprocess.run([*command, "-interaction=nonstopmode", "main.tex"], cwd=folder,
                       capture_output=True, timeout=600)
        return (folder / "main.log").read_text(encoding="utf-8", errors="replace")

    def build(self, folder: Path, engine_flag: str) -> str:
        # The build as the round skill runs it. latexmk can miss an aux change made within one second
        # and stop with the tracked warning; called again it runs nothing, so the repeat forces a run.
        log = self.run_tex(folder, "latexmk", engine_flag)
        for _ in range(2):
            if WARNING not in log:
                break
            log = self.run_tex(folder, "latexmk", engine_flag, "-g")
        return log

    def pages(self, log: str) -> int:
        return int(re.search(r"Output written on \S+ \((\d+) pages?", log).group(1))

    def check_engine(self, engine_flag: str, biber: bool):
        log = self.build(self.folder("tagged", tagged_source(biber)), engine_flag)
        self.assertEqual([line for line in log.splitlines() if line.startswith("!")], [])
        self.assertNotIn(WARNING, log)
        aux = (self.tmp / "tagged" / "main.aux").read_text(encoding="utf-8")
        positions = re.findall(r"^\\chg@pos\{\d+\}\{(C\d+)\}\{-?\d+\}$", aux, re.M)
        self.assertEqual(sorted(positions), TAGS)
        clean = self.build(self.folder("untagged", tagged_source(biber, tags=False)), engine_flag)
        self.assertEqual(self.pages(log), self.pages(clean))

    @unittest.skipUnless(tools("latexmk", "pdflatex", "bibtex"), "pdflatex, bibtex or latexmk is missing")
    def test_pdflatex_with_bibtex(self):
        self.check_engine("-pdf", biber=False)

    @unittest.skipUnless(tools("latexmk", "lualatex", "biber"), "lualatex, biber or latexmk is missing")
    def test_lualatex_with_biber(self):
        self.check_engine("-lualatex", biber=True)

    @unittest.skipUnless(tools("pdflatex"), "pdflatex is missing")
    def test_a_first_run_reports_that_tags_may_have_moved(self):
        log = self.run_tex(self.folder("first", tagged_source(biber=False)), "pdflatex")
        self.assertIn(WARNING, log)

    @unittest.skipUnless(tools("pdflatex", "pdftotext", "pdftoppm"), "pdfLaTeX and Poppler are required")
    def test_inline_math_is_side_by_side_and_display_math_stacks_the_struck_old_term_above_the_new(self):
        source = r"""\documentclass{article}
\usepackage{amsmath}
\usepackage{tracked}
\begin{document}
Inline $x=\chg{C1}{12345}{67890}$ spacing.
\[y=\chg{C2}{24680}{13579}\]
After.
\end{document}
"""
        folder = self.folder("placement", source)
        env = environment(self.tmp / "profile")

        def run(*args):
            result = subprocess.run(args, cwd=folder, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout[-1200:] + result.stderr[-500:])
            return result.stdout

        for _ in range(2):
            run("pdflatex", "-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode", "main.tex")
        log = (folder / "main.log").read_text(encoding="utf-8", errors="replace")
        self.assertNotIn(WARNING, log)
        self.assertNotIn("Overfull", log)
        self.assertEqual(self.pages(log), 1)
        tree = ET.fromstring(run("pdftotext", "-bbox", "main.pdf", "-"))
        words = [w for w in tree.iter() if w.tag.endswith("}word")]
        boxes = {}
        for term in ("C1", "C2", "12345", "67890", "24680", "13579"):
            word, = [w for w in words if w.text == term]
            boxes[term] = tuple(float(word.attrib[key]) for key in ("xMin", "yMin", "xMax", "yMax"))
        left, right = boxes["12345"], boxes["67890"]
        self.assertLess(left[2], right[0])
        self.assertAlmostEqual(left[1], right[1], delta=0.25)
        top, bottom = boxes["24680"], boxes["13579"]
        self.assertLess(top[3], bottom[1])
        self.assertAlmostEqual(top[0], bottom[0], delta=0.25)

        # Equal-width strings of digits make a continuous strike distinguishable from glyph strokes.
        ppm = run("pdftoppm", "-singlefile", "-r", "216", "main.pdf")
        magic, size, maximum, pixels = ppm.split(b"\n", 3)
        width, height = map(int, size.split())
        self.assertEqual((magic, maximum, len(pixels)), (b"P6", b"255", 3 * width * height))
        for term, old in (("12345", True), ("67890", False), ("24680", True), ("13579", False)):
            with self.subTest(term=term):
                x0, y0, x1, y1 = (round(v * 3) for v in boxes[term])
                rows = []
                for y in range(y0, y1):
                    start, end = 3 * (width * y + x0), 3 * (width * y + x1)
                    rgb = zip(pixels[start:end:3], pixels[start + 1:end:3], pixels[start + 2:end:3])
                    red = blue = 0
                    for r, g, b in rgb:
                        red += r > max(g, b) + 45
                        blue += b > max(r, g) + 45
                    self.assertEqual(blue if old else red, 0)
                    rows.append((red if old else blue) / (x1 - x0))
                self.assertGreater(sum(rows), 2, "colored glyphs must be visible")
                middle = rows[len(rows) // 3:2 * len(rows) // 3]
                if old:
                    self.assertGreater(max(middle), 0.95)
                else:
                    self.assertLess(max(rows), 0.8)

    @unittest.skipUnless(tools("latexmk", "pdflatex"), "pdflatex or latexmk is missing")
    def test_a_change_in_a_caption_or_a_heading_has_one_tag(self):
        folder = self.folder("copies", COPIED)
        log = self.build(folder, "-pdf")
        self.assertEqual([line for line in log.splitlines() if line.startswith("!")], [])
        self.assertNotIn(WARNING, log)
        self.assertGreater(self.pages(log), 1)
        aux = (folder / "main.aux").read_text(encoding="utf-8")
        # The list of figures and every running head show both changes again, as copies.
        self.assertEqual(sorted(re.findall(r"^\\chg@pos\{\d+\}\{(C\d+)\}", aux, re.M)), ["C7", "C8"])
        self.assertIn("\\chgcopy {C7}{Temperature}{Steady temperature}", (folder / "main.lof").read_text(encoding="utf-8"))

    @unittest.skipUnless(tools("latexmk", "pdflatex"), "pdflatex or latexmk is missing")
    def test_a_change_in_a_heading_reads_as_its_new_text_in_the_outline(self):
        folder = self.folder("bookmarks", BOOKMARKED)
        log = self.build(folder, "-pdf")
        self.assertEqual([line for line in log.splitlines() if line.startswith("!")], [])
        self.assertNotIn(WARNING, log)
        aux = (folder / "main.aux").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"^\\chg@pos\{\d+\}\{(C\d+)\}", aux, re.M), ["C1", "C2"])
        # hyperref writes these strings in UTF-16 with octal escapes.
        def text(s):
            return re.sub(r"\\(\d{3})", lambda m: chr(int(m.group(1), 8)), s).encode("latin-1").decode("utf-16-be").lstrip("\ufeff")
        # A deletion leaves one space, as accepted text does.
        out = (folder / "main.out").read_text(encoding="latin-1")
        self.assertEqual([text(t) for t in re.findall(r"\{section\.\d\}\{(.*?)\}\{", out)],
                         ["Heat conduction equation", "Pure deletion"])
        # A pdftitle set in the preamble reads the new text too.
        title = re.search(rb"/Title\((.*?)\)", (folder / "main.pdf").read_bytes()).group(1).decode("latin-1")
        self.assertEqual(text(title), "On mass transfer")

    def drawn(self, name: str, source: str):
        log = self.build(self.folder(name, source), "-pdf")
        self.assertEqual([line for line in log.splitlines() if line.startswith("!")], [])
        self.assertNotIn(WARNING, log)
        return re.findall(r"^DRAWN (C\d+) (\d+)", log, re.M)

    @unittest.skipUnless(tools("latexmk", "pdflatex"), "pdflatex or latexmk is missing")
    def test_a_heading_named_elsewhere_has_one_tag_at_its_first_place(self):
        self.assertEqual(self.drawn("named", NAMED), [("C2", "1"), ("C1", "2")])

    @unittest.skipUnless(tools("latexmk", "pdflatex"), "pdflatex or latexmk is missing")
    def test_expanded_text_keeps_its_tag(self):
        self.assertEqual(self.drawn("expanded", EXPANDED), [("C1", "1"), ("C2", "2")])

    @unittest.skipUnless(tools("latexmk", "pdflatex"), "pdflatex or latexmk is missing")
    def test_a_caption_keeps_its_tag_with_the_caption_package(self):
        self.assertEqual(self.drawn("captioned", CAPTIONED), [("C1", "2")])

    @unittest.skipUnless(tools("latexmk", "pdflatex"), "pdflatex or latexmk is missing")
    def test_a_heading_in_lower_case_keeps_its_tag(self):
        self.assertEqual(self.drawn("lower", LOWER), [("C1", "2")])

    @unittest.skipUnless(tools("latexmk", "pdflatex"), "pdflatex or latexmk is missing")
    def test_a_chapter_left_out_has_no_tag_on_another_page(self):
        def main(only):
            return ("\\documentclass{report}\n\\usepackage{tracked}\n" + DRAWN + only + "\\begin{document}\n"
                    "\\tableofcontents\n\\include{one}\n\\include{two}\n\\end{document}\n")
        folder = self.folder("included", main(""))
        for name, tag in [("one", "C1"), ("two", "C2")]:
            (folder / f"{name}.tex").write_text(f"\\chapter{{Heat \\chg{{{tag}}}{{flow}}{{flux}}}}\n", encoding="utf-8")
        self.build(folder, "-pdf")
        (folder / "main.tex").write_text(main("\\includeonly{two}\n"), encoding="utf-8")
        log = self.build(folder, "-pdf")
        self.assertNotIn(WARNING, log)
        self.assertEqual(re.findall(r"^DRAWN (C\d+) (\d+)", log, re.M), [("C2", "2")])

    @unittest.skipUnless(tools("latexmk", "pdflatex"), "pdflatex or latexmk is missing")
    def test_a_change_set_only_as_copies_has_its_tag_at_the_first(self):
        self.assertEqual(self.drawn("short", SHORT), [("C1", "2")])

    @unittest.skipUnless(tools("latexmk", "pdflatex"), "pdflatex or latexmk is missing")
    def test_a_contents_list_of_amsart_builds(self):
        self.assertEqual(self.drawn("amsart", AMSART), [("C1", "1")])

    @unittest.skipUnless(tools("pdflatex"), "pdflatex is missing")
    def test_old_and_new_text_are_set_apart(self):
        log = self.run_tex(self.folder("gaps", GAPS), "pdflatex")
        self.assertEqual([line for line in log.splitlines() if line.startswith("!")], [])
        # The gap is 0.25em of the text's font. A new text that starts with a space, a tie or a control space,
        # or an old text that ends with one, gets none, and a conditional at the start of a new text is read
        # safely. A line does not break at the gap, and a \quad after it is still a place to break.
        self.assertEqual(re.search(r"^GAPS (.*)$", log, re.M).group(1).split(), ["0.0pt"] * 8)
        self.assertEqual(re.search(r"^LINES (.*)$", log, re.M).group(1).split(), ["1", "2"])

    @unittest.skipUnless(tools("pdflatex"), "pdflatex is missing")
    def test_a_command_the_paper_already_defines_stops_the_run(self):
        # Without the check, a paper's own \chg is replaced in silence, and "First \chg{revised} sentence."
        # prints "First s entence." with no error. With it, the run has one error for the taken command, the
        # paper's command still works, and none of the other commands is defined.
        names = ["chg", "chgcopy", "chgmark", "chgtagfont", "chggap", "chgtagsep", "chgtaggap"]
        for name in names:
            with self.subTest(name=name):
                others = "".join("\\ifdefined\\%s %s\\fi" % (n, n) for n in names if n != name)
                source = ("\\documentclass{article}\n\\newcommand{\\%s}[1]{\\typeout{KEPT #1}}\n"
                          "\\usepackage{tracked}\n\\typeout{DEFINED[%s]}\n\\begin{document}\n"
                          "First \\%s{revised} sentence.\n\\end{document}\n" % (name, others, name))
                log = self.run_tex(self.folder(name, source), "pdflatex")
                errors = [line for line in log.splitlines() if line.startswith("!")]
                self.assertEqual(errors, ["! Package tracked Error: \\%s is already defined." % name])
                self.assertIn("KEPT revised", log)
                self.assertIn("DEFINED[]", log)

    @unittest.skipUnless(tools("pdflatex"), "pdflatex is missing")
    def test_each_taken_command_has_its_error_and_a_relax_name_is_free(self):
        # \csname chgmark\endcsname leaves \chgmark as \relax, which \newcommand also treats as free.
        source = ("\\documentclass{article}\n\\def\\chg{X}\\def\\chggap{Y}\\csname chgmark\\endcsname\n"
                  "\\usepackage{tracked}\n\\begin{document}\nText.\n\\end{document}\n")
        log = self.run_tex(self.folder("two", source), "pdflatex")
        errors = [line for line in log.splitlines() if line.startswith("!")]
        self.assertEqual(errors, ["! Package tracked Error: \\chg is already defined.",
                                  "! Package tracked Error: \\chggap is already defined."])


    @unittest.skipUnless(tools("pdflatex"), "pdflatex is missing")
    def test_a_command_defined_while_the_packages_of_tracked_load_is_seen(self):
        # The check runs after xcolor and ulem load, so a command that their loading defines is seen too.
        source = ("\\documentclass{article}\n\\AddToHook{package/xcolor/after}{\\newcommand{\\chg}[1]{\\typeout{KEPT #1}}}\n"
                  "\\usepackage{tracked}\n\\begin{document}\nFirst \\chg{revised} sentence.\n\\end{document}\n")
        log = self.run_tex(self.folder("hook", source), "pdflatex")
        self.assertEqual([line for line in log.splitlines() if line.startswith("!")],
                         ["! Package tracked Error: \\chg is already defined."])
        self.assertIn("KEPT revised", log)


try:
    import fitz  # PyMuPDF, to read the color of the words around a change
except ImportError:
    fitz = None


@unittest.skipUnless(tools("pdflatex") and fitz is not None, "pdflatex and PyMuPDF are required")
class MathChanges(unittest.TestCase):
    """A change in math mode builds, keeps the color of the text around it, and is undone exactly."""

    PAPER = r"""\documentclass{article}
\usepackage{amsmath}
\begin{document}
Inline $a=b$ then INLINE.
\begin{equation}
x=\xi_n N\,M.
\end{equation}
Then DISPLAY.
\begin{equation}
\xi=\left[1+2\sum_{k=1}^{N-1}\left(1-\frac{k}{N}\right)\rho^k\right]^{-1}.
\end{equation}
Then BRACKET.
\begin{equation}
\begin{aligned}
u&=\frac{1}{\sqrt{\xi}},\\
w&=\xi\left[\begin{aligned}&a\\&b\end{aligned}\right]^{-1}.
\end{aligned}
\end{equation}
Then ALIGNED.
\end{document}
"""
    EDITS = [
        ("$a=b$", "$a=c$"),
        (r"\xi_n N\,M", r"\frac{N\,M}{\mathcal{C}_n}"),
        (r"\xi=\left[1+2\sum_{k=1}^{N-1}\left(1-\frac{k}{N}\right)\rho^k\right]^{-1}",
         r"\mathcal{C}=1+2\sum_{k=1}^{N-1}\left(1-\frac{k}{N}\right)\rho^k"),
        (r"\frac{1}{\sqrt{\xi}}", r"\sqrt{\mathcal{C}}"),
        (r"\xi\left[\begin{aligned}&a\\&b\end{aligned}\right]^{-1}",
         r"\mathcal{C}\left[\begin{aligned}&a\\&b\end{aligned}\right]"),
    ]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pt-math-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = environment(self.root / "profile")

    def paper(self, name):
        p = self.root / name
        p.mkdir()
        (p / "main.tex").write_bytes(self.PAPER.encode())
        setup.setup(p, "math", "main.tex", "pdflatex main.tex", False)
        return p

    def compile(self, p):
        for run in range(3):
            done = subprocess.run(["pdflatex", "-no-shell-escape", "-halt-on-error", "-file-line-error",
                                   "-interaction=nonstopmode", "main.tex"], cwd=p, env=self.env,
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
            log = (p / "main.log").read_text(encoding="utf-8", errors="replace")
            self.assertEqual(done.returncode, 0, done.stdout[-1200:])
            if run >= 1 and WARNING not in log:
                break
        self.assertNotIn(WARNING, log)
        self.assertNotIn("Overfull \\hbox", log)
        return log

    def colors(self, p) -> dict[str, int]:
        """The color of each marker word, as an sRGB integer."""
        found = {}
        with fitz.open(p / "main.pdf") as pdf:
            for block in pdf[0].get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    for span in line["spans"]:
                        for word in ("INLINE", "DISPLAY", "BRACKET", "ALIGNED"):
                            if word in span["text"]:
                                found[word] = span["color"]
        return found

    def test_changes_in_math_build_and_are_undone_exactly(self):
        p = self.paper("math")
        original = (p / "main.tex").read_bytes()
        apply.apply(p, [{"file": "main.tex", "old": old, "new": new, "why": "Notation."} for old, new in self.EDITS])
        self.compile(p)
        aux = (p / "main.aux").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"^\\chg@pos\{\d+\}\{(C\d+)\}\{-?\d+\}$", aux, re.M),
                         ["C1", "C2", "C3", "C4", "C5"])
        # The color of the old and the new math ends with the change.
        self.assertEqual(self.colors(p), dict.fromkeys(("INLINE", "DISPLAY", "BRACKET", "ALIGNED"), 0))
        accepted = self.root / "accepted"
        shutil.copytree(p, accepted)
        decide.decide(accepted, [{"change": f"C{i}", "decision": "accepted", "via": "chat"} for i in range(1, 6)],
                      "Author")
        expected = original
        for old, new in self.EDITS:
            expected = expected.replace(old.encode(), new.encode())
        self.assertEqual((accepted / "main.tex").read_bytes(), expected)
        self.compile(accepted)
        decide.decide(p, [{"change": f"C{i}", "decision": "rejected", "via": "chat"} for i in range(1, 6)], "Author")
        self.assertEqual((p / "main.tex").read_bytes(), original)
        self.compile(p)


if __name__ == "__main__":
    unittest.main()
