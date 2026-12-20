"""tex/tracked.sty under pdfLaTeX with BibTeX and under LuaLaTeX with Biber.

Each build runs the example paper with six changes through latexmk. The
changes cover a citation with and without an optional argument, inline math
in both forms, an emphasis, a percent sign, a tie, an insertion and a
deletion, and two tags on one line.
"""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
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


class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pt-tracked-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def folder(self, name: str, source: str) -> Path:
        folder = self.tmp / name
        folder.mkdir()
        shutil.copy(EXAMPLE / "refs.bib", folder)
        shutil.copy(REPO / "tex" / "tracked.sty", folder)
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


if __name__ == "__main__":
    unittest.main()
