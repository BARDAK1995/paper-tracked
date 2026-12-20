"""apply writes tracked changes, and version checks that the tags have settled."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import EXAMPLE, ORIGINAL, REPO, ROUND1, SCRIPTS, paper_copy, without_tags  # noqa: E402
from ptlib import UsageError  # noqa: E402
from ptlib import apply, record, tex, version  # noqa: E402


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pt-apply-"))
        self.paper = paper_copy(self.tmp / "paper")
        self.main = self.paper / "main.tex"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def source(self) -> str:
        return tex.read_source(self.main)

    def refused(self, edits, message):
        before = self.source()
        files = sorted(os.listdir(record.record_dir(self.paper))) if record.record_dir(self.paper).is_dir() else []
        with self.assertRaisesRegex(UsageError, message):
            apply.apply(self.paper, edits)
        self.assertEqual(self.source(), before, "a refused apply changed the source")
        after = sorted(os.listdir(record.record_dir(self.paper))) if record.record_dir(self.paper).is_dir() else []
        self.assertEqual(after, files, "a refused apply wrote to the record")


class FixtureRound(Case):
    def test_the_fixture_edits_become_three_tagged_changes(self):
        results = apply.apply(self.paper, ROUND1)
        self.assertEqual([r["change"] for r in results], ["C1", "C2", "C3"])
        text = self.source()
        self.assertIn("\\chg{C1}{this process\n\\citep{fourier1822}}{heat flow in solids \\citep{fourier1822}}", text)
        self.assertIn("the law\\chg{C2}{}{ of heat conduction} and its steady", text)
        self.assertIn("general case\\chg{C3}{ and many other\ngeometries}{}.", text)
        self.assertEqual(without_tags(text, "old"), ORIGINAL)
        rows = record.export(self.paper)
        self.assertEqual([(r["key"], r["state"]) for r in rows],
                         [("heat/C1", "undecided"), ("heat/C2", "undecided"), ("heat/C3", "undecided")])
        first = rows[0]["proposed"]
        self.assertEqual((first["note"], first["on"], first["line"]), ("N1", "original", text[:text.index("\\chg{C1}")].count("\n") + 1))
        self.assertEqual(first["before_plain"], "this process [fourier1822]")
        self.assertEqual(first["after_plain"], "heat flow in solids [fourier1822]")

    def test_a_file_with_crlf_line_ends_changes_only_inside_its_passages(self):
        crlf = ORIGINAL.replace("\n", "\r\n")
        self.main.write_bytes(crlf.encode("utf-8"))
        apply.apply(self.paper, ROUND1)
        text = self.main.read_bytes().decode("utf-8")
        self.assertEqual(without_tags(text, "old"), crlf)
        self.assertNotIn("\n", text.replace("\r\n", ""))
        for row in record.export(self.paper):
            self.assertNotIn("\r", row["proposed"]["before_tex"] + row["proposed"]["after_tex"])

    def test_the_command_line_applies_the_fixture(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "pt.py"), "apply", "--paper", str(self.paper),
                                 "--edits", str(EXAMPLE / "fixtures" / "round1.json")], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([r["change"] for r in json.loads(result.stdout)], ["C1", "C2", "C3"])


class Refusals(Case):
    def test_a_passage_found_twice_is_refused(self):
        self.refused([{"file": "main.tex", "old": "the", "new": "a", "why": "w"}], "more than once")

    def test_a_passage_not_found_is_refused(self):
        self.refused([{"file": "main.tex", "old": "a cold rod", "new": "a rod", "why": "w"}], "does not occur")

    def test_an_id_that_stands_twice_is_refused(self):
        self.main.write_text(ORIGINAL.replace("A thin rod", "\\chg{C4}{A}{The} thin \\chg{C4}{rod}{bar}"), encoding="utf-8")
        self.refused([{"file": "main.tex", "old": "steady\ntemperature profile", "new": "linear profile", "why": "w"}],
                     "C4 stands twice")

    def test_nothing_is_written_when_one_edit_is_refused(self):
        self.refused([ROUND1[0], {"file": "main.tex", "old": "the", "new": "a", "why": "w"}], "Edit 2")

    def test_a_passage_that_cuts_through_a_pending_change_is_refused(self):
        apply.apply(self.paper, ROUND1[:1])
        self.refused([{"file": "main.tex", "old": "governs \\chg{C1}{this", "new": "x", "why": "w"}], "cuts through")

    def test_text_that_cannot_sit_in_one_argument_is_refused(self):
        cases = {"paragraph break": ({"old": "of the plugin.\n\n\\section{The heat equation}"}, "paragraph"),
                 "environment": ({"old": "obeys\n\\begin{equation}"}, "begin"),
                 "braces": ({"old": "\\partial T}{\\partial t}"}, "braces")}
        for label, (fields, message) in cases.items():
            with self.subTest(label):
                self.refused([{"file": "main.tex", "new": "x", "why": "w", **fields}], message)

    def test_an_edit_with_an_unknown_field_or_no_reason_is_refused(self):
        self.refused([{"file": "main.tex", "old": "A thin rod", "new": "A rod", "why": "w", "id": "C9"}], "fields")
        self.refused([{"file": "main.tex", "old": "A thin rod", "new": "A rod"}], "reason")

    def test_a_file_outside_the_paper_is_refused(self):
        self.refused([{"file": "../main.tex", "old": "A thin rod", "new": "A rod", "why": "w"}], "not a .tex source")


class Ids(Case):
    def test_the_next_id_follows_the_record_and_the_source(self):
        record.write_op(self.paper, "apply", "agent", [{
            "event": "decided", "change": "C7", "decision": "accepted", "via": "chat", "note": None,
            "commit": None, "text_as_decided_plain": "x", "replaced_by": None}])
        self.main.write_text(ORIGINAL.replace("A thin rod", "\\chg{C3}{A}{The} thin rod"), encoding="utf-8")
        results = apply.apply(self.paper, [{"file": "main.tex", "old": "steady\ntemperature profile",
                                            "new": "linear profile", "why": "w"}])
        self.assertEqual(results[0]["change"], "C8")


class PendingText(Case):
    def test_replaces_supersedes_the_pending_change(self):
        apply.apply(self.paper, ROUND1)
        results = apply.apply(self.paper, [{"file": "main.tex", "replaces": "C1", "note": "N4",
                                            "new": "heat flow \\citep{fourier1822}", "why": "Shorter."}])
        self.assertEqual((results[0]["change"], results[0]["superseded"]), ("C4", ["C1"]))
        text = self.source()
        self.assertNotIn("\\chg{C1}", text)
        self.assertIn("\\chg{C4}{this process\n\\citep{fourier1822}}{heat flow \\citep{fourier1822}}", text)
        self.assertEqual(without_tags(text, "old"), ORIGINAL)
        rows = {r["key"]: r for r in record.export(self.paper)}
        self.assertEqual(rows["heat/C1"]["state"], "superseded")
        self.assertEqual(rows["heat/C1"]["decided"]["replaced_by"], "C4")
        self.assertEqual(rows["heat/C4"]["proposed"]["on"], "pending")

    def test_a_passage_that_holds_a_whole_pending_change_folds_it(self):
        apply.apply(self.paper, ROUND1)
        text = self.source()
        start = text.index("Fourier gave the law that governs ")
        end = text.index("This short paper")
        results = apply.apply(self.paper, [{"file": "main.tex", "old": text[start:end],
                                            "new": "Fourier gave its law. ", "why": "Shorter."}])
        self.assertEqual(results[0]["superseded"], ["C1"])
        self.assertEqual(without_tags(self.source(), "old"), ORIGINAL)


class Version(Case):
    def build_output(self, log: str):
        time.sleep(0.05)
        (self.paper / "main.pdf").write_bytes(b"%PDF-1.5 fixture")
        (self.paper / "main.log").write_text(log, encoding="utf-8")

    def test_a_settled_build_becomes_the_next_version(self):
        self.build_output("Output written on main.pdf (2 pages, 1234 bytes).\n")
        self.assertEqual(version.version(self.paper)["version"], "v1")
        self.build_output("Output written on main.pdf (3 pages, 1234 bytes).\n")
        result = version.version(self.paper, commit="abc1234")
        self.assertEqual((result["version"], result["pages"]), ("v2", 3))

    def test_a_log_with_the_tag_warning_is_refused(self):
        self.build_output(f"{version.WARNING}\n(tracked) Rerun to get them right.\n"
                          "Output written on main.pdf (2 pages, 1234 bytes).\n")
        with self.assertRaisesRegex(UsageError, "not settled"):
            version.version(self.paper)

    def test_errors_are_listed_in_both_forms_of_the_log(self):
        # With -file-line-error a LaTeX error line starts with the file and the line number, not with "! ".
        lines = ["! Undefined control sequence.", "./tracked.sty:84: Package tracked Error: \\chg is already defined.",
                 "C:/paper/main.tex:12: Undefined control sequence.", "./sec:a.tex:20: Undefined control sequence."]
        self.build_output("\n".join(["LaTeX Warning: Reference `x' on page 1 undefined on input line 12.",
                                      "Timeline:12: finished",
                                      "Overfull \\hbox (1.2pt too wide) in paragraph at lines 12--13", *lines,
                                      "Output written on main.pdf (2 pages, 1234 bytes).", ""]))
        self.assertEqual(version.version(self.paper)["errors"], lines)

    def test_a_pdf_older_than_the_source_is_refused(self):
        self.build_output("Output written on main.pdf (2 pages, 1234 bytes).\n")
        old = time.time() - 60
        os.utime(self.paper / "main.pdf", (old, old))
        with self.assertRaisesRegex(UsageError, "older than the source"):
            version.version(self.paper)

    @unittest.skipUnless(shutil.which("latexmk") and shutil.which("pdflatex"), "latexmk or pdflatex is missing")
    def test_apply_then_build_then_version(self):
        shutil.copy(REPO / "tex" / "tracked.sty", self.paper)
        self.main.write_text(ORIGINAL.replace("\\usepackage{natbib}\n", "\\usepackage{natbib}\n\\usepackage{tracked}\n"),
                             encoding="utf-8")
        apply.apply(self.paper, ROUND1)
        subprocess.run(["latexmk", "-pdf", "-interaction=nonstopmode", "main.tex"], cwd=self.paper,
                       capture_output=True, timeout=600)
        result = version.version(self.paper)
        self.assertEqual((result["version"], result["errors"]), ("v1", []))


if __name__ == "__main__":
    unittest.main()
