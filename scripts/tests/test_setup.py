"""Setup of a paper, and the style check of its edits."""
import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import EXAMPLE, PACKAGE, ROUND1  # noqa: E402
from papertracked import UsageError, page, setup, style, version  # noqa: E402


class Setup(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pt-setup-"))
        self.paper = self.tmp / "paper"
        self.paper.mkdir()
        for name in ("main.tex", "refs.bib"):
            shutil.copy(EXAMPLE / name, self.paper)
        self.main = self.paper / "main.tex"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_setup(self, **kw):
        args = dict(desk="hosted", name="heat", main="main.tex", build="latexmk -pdf", commit_rounds=True)
        args.update(kw)
        return setup.setup(self.paper, **args)

    def test_setup_writes_the_settings_and_reads_tracked_into_the_preamble(self):
        result = self.run_setup()
        folder = self.paper / ".papertracked"
        self.assertEqual(json.loads((folder / "paper.json").read_text(encoding="utf-8")),
                         {"record_format": 2, "desk": {"kind": "hosted"}, "paper": "heat", "main": "main.tex",
                          "build": "latexmk -pdf", "commit_rounds": True})
        text = self.main.read_text(encoding="utf-8")
        self.assertEqual(text.count("\\usepackage{tracked}"), 1)
        self.assertLess(text.index("\\usepackage{tracked}"), text.index("\\begin{document}"))
        self.assertEqual(text.replace("\\usepackage{tracked}\n", ""), (EXAMPLE / "main.tex").read_text(encoding="utf-8"))
        self.assertEqual((self.paper / "tracked.sty").read_bytes(), (PACKAGE / "tex" / "tracked.sty").read_bytes())
        self.assertFalse((folder / "page.html").exists())
        self.assertNotIn(".papertracked/page.html", result["written"])
        self.assertEqual(page.stage(self.paper).read_bytes(), page.render("hosted").encode("utf-8"))
        self.assertEqual((folder / ".gitignore").read_text(encoding="utf-8"), "work/\npage.html\n/pdfs/\n")
        self.assertTrue((folder / "record").is_dir())
        self.assertEqual(style.patterns(self.paper), [])
        self.assertIn("main.tex", result["written"])

    def test_a_load_line_that_stands_is_kept(self):
        text = (EXAMPLE / "main.tex").read_text(encoding="utf-8").replace("\\begin{document}", "\\usepackage{tracked}\n\\begin{document}")
        self.main.write_text(text, encoding="utf-8")
        self.assertNotIn("main.tex", self.run_setup()["written"])
        self.assertEqual(self.main.read_text(encoding="utf-8"), text)

    def test_crlf_line_ends_are_kept(self):
        crlf = (EXAMPLE / "main.tex").read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        self.main.write_bytes(crlf)
        self.run_setup()
        self.assertEqual(self.main.read_bytes(), crlf.replace(b"\\begin{document}", b"\\usepackage{tracked}\r\n\\begin{document}", 1))

    def test_refusals(self):
        for kw, message in ((dict(name="my paper"), "short name"), (dict(main="paper.tex"), "not a .tex file"),
                            (dict(build=" "), "build command"), (dict(main="refs.bib"), "not a .tex file")):
            with self.subTest(message), self.assertRaisesRegex(UsageError, message):
                self.run_setup(**kw)
        self.run_setup()
        with self.assertRaisesRegex(UsageError, "already set up"):
            self.run_setup()

    def test_a_tracked_sty_of_the_paper_is_not_replaced(self):
        # A paper's own tracked.sty would be lost, and its \chg replaced by the plugin's with no error.
        own = b"\\newcommand{\\chg}[1]{#1}\n"
        (self.paper / "tracked.sty").write_bytes(own)
        source = self.main.read_bytes()
        with self.assertRaisesRegex(UsageError, "tracked.sty already exists"):
            self.run_setup()
        self.assertEqual((self.paper / "tracked.sty").read_bytes(), own)
        self.assertEqual(self.main.read_bytes(), source)
        self.assertFalse((self.paper / ".papertracked").exists())
        (self.paper / "tracked.sty").write_bytes((PACKAGE / "tex" / "tracked.sty").read_bytes())
        self.run_setup()

    @unittest.skipUnless(shutil.which("latexmk") and shutil.which("pdflatex"), "latexmk or pdflatex is missing")
    def test_a_set_up_paper_builds_with_its_default_command_and_records_its_first_version(self):
        # latexmk without a file name builds every .tex file of the folder, so the shipped macros must not be one.
        build = self.run_setup()["settings"]["build"]
        done = subprocess.run(shlex.split(build) + ["-interaction=nonstopmode"], cwd=self.paper, capture_output=True,
                              text=True, stdin=subprocess.DEVNULL, timeout=600)
        self.assertEqual(done.returncode, 0, done.stdout[-2000:])
        self.assertEqual(sorted(p.name for p in self.paper.glob("tracked.*")), ["tracked.sty"])
        self.assertEqual(version.version(self.paper, exit_code=done.returncode)["version"], "v1")


class Style(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pt-style-"))
        self.paper = self.tmp / "paper"
        self.paper.mkdir()
        for name in ("main.tex", "refs.bib"):
            shutil.copy(EXAMPLE / name, self.paper)
        setup.setup(self.paper, "heat", "main.tex", "latexmk -pdf", False)
        self.rules = self.paper / ".papertracked" / "style.md"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_hits_are_listed_beside_their_edit(self):
        self.rules.write_text(self.rules.read_text(encoding="utf-8") + "- `heat flow` Say heat conduction.\n- `---|\u2014` No dashes.\n\n"
                              "## Other\n\n- `law` Not a pattern, because it stands outside the section.\n", encoding="utf-8")
        found = style.check(self.paper, ROUND1 + [{"file": "main.tex", "old": "x", "new": "a law---and more", "note": "N9"}])
        self.assertEqual([(f["edit"], f["note"], [h["text"] for h in f["hits"]]) for f in found],
                         [(1, "N1", ["heat flow"]), (4, "N9", ["---"])])
        self.assertEqual(found[0]["hits"][0]["reason"], "Say heat conduction.")

    def test_the_template_has_no_pattern(self):
        self.assertEqual(style.check(self.paper, ROUND1), [])

    def test_a_pattern_that_is_no_regular_expression_is_refused(self):
        self.rules.write_text("## Patterns\n\n- `(unclosed` Broken.\n", encoding="utf-8")
        with self.assertRaisesRegex(UsageError, "line 3"):
            style.patterns(self.paper)


if __name__ == "__main__":
    unittest.main()
