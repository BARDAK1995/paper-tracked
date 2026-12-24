"""A failed host build must never become a paper version or an update to the desk."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import EXAMPLE, ROUND1, PaperCase, snapshot  # noqa: E402
from isolated import environment  # noqa: E402
from papertracked import UsageError, apply, decide, page, record, version  # noqa: E402

COMMIT = "a" * 40
NOTES = json.loads((EXAMPLE / "fixtures" / "notes1.json").read_text(encoding="utf-8"))
DECISIONS = decide.load_decisions(EXAMPLE / "fixtures" / "finalize1.json")


class Build(PaperCase):
    def assert_refused(self, exit_code=0):
        """An unsuccessful build cannot change the paper or the version store."""
        before = snapshot(self.paper)
        with self.assertRaises(UsageError):
            version.version(self.paper, exit_code=exit_code)
        self.assertEqual(snapshot(self.paper), before)

    def test_a_failed_command_can_leave_a_perfectly_good_old_pdf_and_log(self):
        self.build_output()
        version.version(self.paper, exit_code=0)
        self.assert_refused(1)
        self.assert_refused(-9)
        before = snapshot(self.paper)
        self.pt("version", "--exit-code", "12", refused=True)
        self.assertEqual(snapshot(self.paper), before)

    def test_removed_check_and_commit_protocols_cannot_supply_an_exit_status(self):
        self.build_output()
        before = snapshot(self.paper)
        for kw in ({}, {"commit": COMMIT}, {"commit": COMMIT, "exit_code": 0},
                   {"build_id": "0" * 64}, {"build_id": "1" * 64, "exit_code": 0}):
            with self.subTest(kw=kw), self.assertRaises(TypeError):
                version.version(self.paper, **kw)
        self.assertFalse(hasattr(version, "inspect_build"))
        self.assertIn("invalid choice", self.pt("build-check", "--exit-code", "0", refused=True).stderr)
        self.pt("version", refused=True)
        self.pt("version", "--commit", COMMIT, "--exit-code", "0", refused=True)
        self.pt("version", "--build-id", "0" * 64, "--exit-code", "0", refused=True)
        self.assertEqual(snapshot(self.paper), before)

    def test_each_error_format_stops_the_cli_and_library_even_with_pages(self):
        for error in ("! Undefined control sequence.", "./tracked.sty:84: Package tracked Error: \\chg is already defined."):
            with self.subTest(error=error):
                self.build_output(error)
                self.assert_refused()
                before = snapshot(self.paper)
                done = self.pt("version", "--exit-code", "0", refused=True)
                self.assertIn(error, done.stderr)
                self.assertEqual(snapshot(self.paper), before)

    def test_an_error_mentioning_a_warning_or_info_is_still_an_error(self):
        for line in ("./main.tex:12: LaTeX Error: Warning: missing input file.",
                     "./tracked.sty:84: Package tracked Error: expected Info: before the name."):
            with self.subTest(line=line):
                self.build_output(line)
                self.assert_refused()

    def test_file_line_diagnostics_can_also_be_ordinary_warnings_or_info(self):
        self.build_output("./main.tex:12: LaTeX Warning: A reference may have changed.\n"
                          "./main.tex:15: Package hyperref Info: Link coloring ON.")
        self.assertEqual(version.version(self.paper, exit_code=0)["errors"], [])

    def test_unsettled_and_incomplete_outputs_are_refused(self):
        self.build_output(version.WARNING + "\n(tracked) Rerun to get them right.")
        self.assert_refused()
        self.log.write_text("No pages of output.\n", encoding="utf-8")
        self.assert_refused()
        for path in (self.pdf, self.log, self.main):
            with self.subTest(missing=path.name):
                self.build_output()
                path.unlink()
                self.assert_refused()

    def test_the_output_must_be_the_expected_pdf_with_at_least_one_page(self):
        self.build_output()
        for line in ("Output written on different.pdf (2 pages, 1234 bytes).",
                     "Output written on main.pdf (0 pages, 1234 bytes)."):
            with self.subTest(line=line):
                self.log.write_text(line + "\n", encoding="utf-8")
                self.assert_refused()
        self.build_output(pdf=b"This file is not a PDF.")
        self.assert_refused()

    def test_only_the_same_job_and_known_intermediate_extensions_may_describe_a_pdf(self):
        for suffix in ("xdv", "dvi"):
            with self.subTest(suffix=suffix):
                self.build_output()
                line = f"Output written on main.{suffix} (2 pages, 1234 bytes).\n"
                self.log.write_text(line, encoding="utf-8")
                self.assertEqual(version.version(self.paper, exit_code=0)["pages"], 2)
                self.assert_refused(12)
                for diagnostic in ("! Undefined control sequence.", version.WARNING):
                    self.log.write_text(diagnostic + "\n" + line, encoding="utf-8")
                    self.assert_refused()
                self.log.write_text(line, encoding="utf-8")
                self.pdf.unlink()
                self.assert_refused()
                self.pdf.write_bytes(b"not a converted PDF")
                self.assert_refused()
        self.build_output()
        for name in ("different.xdv", "main2.dvi", "main.ps", "main.pdf.log", "main.foo", "main"):
            with self.subTest(name=name):
                self.log.write_text(f"Output written on {name} (2 pages, 1234 bytes).\n", encoding="utf-8")
                self.assert_refused()

    def test_both_outputs_must_be_current_for_every_source_and_the_macros(self):
        section = self.paper / "sections" / "part.tex"
        section.parent.mkdir()
        section.write_text("A separate section.", encoding="utf-8")
        self.build_output()
        # Exactly one newer input and one stale output. Avoid sleeps and filesystem clock precision.
        base = self.pdf.stat().st_mtime - 100
        for source in (self.main, section, self.style):
            for output in (self.log, self.pdf):
                with self.subTest(newer=source.name, older=output.name):
                    for path in (self.main, section, self.style):
                        t = base + 30 if path == source else base
                        os.utime(path, (t, t))
                    for path in (self.pdf, self.log):
                        t = base + (20 if path == output else 40)
                        os.utime(path, (t, t))
                    self.assert_refused()

    def test_the_successful_version_preserves_the_actual_bytes_in_either_git_mode(self):
        settings = self.paper / ".papertracked/paper.json"
        for commit_rounds in (False, True):
            with self.subTest(commit_rounds=commit_rounds):
                settings.write_text(json.dumps(dict(record.paper_settings(self.paper), commit_rounds=commit_rounds)),
                                    encoding="utf-8")
                self.build_output("! Undefined control sequence.")
                failed = snapshot(self.paper)
                self.pt("version", "--exit-code", "0", refused=True)
                self.assertEqual(snapshot(self.paper), failed)
                self.build_output(pdf=b"%PDF-1.5 " + str(commit_rounds).encode())
                content = self.pdf.read_bytes()
                digest = hashlib.sha256(content).hexdigest()
                expected = "v2" if commit_rounds else "v1"
                args = ("version", "--exit-code", "0")
                saved = json.loads(self.pt(*args).stdout)
                self.assertEqual((saved["version"], saved["pages"], saved["errors"]), (expected, 2, []))
                event = record.read_events(self.paper)[-1]
                self.assertEqual((event["commit"], event["pdf_sha256"]), (None, digest))
                self.assertEqual((self.paper / ".papertracked/pdfs" / (digest + ".pdf")).read_bytes(), content)
                after = snapshot(self.paper)
                self.assertEqual(json.loads(self.pt(*args).stdout), saved)
                self.assertEqual(snapshot(self.paper), after)

    def test_a_retry_rechecks_macro_bytes_log_and_freshness_before_reusing_the_version(self):
        self.build_output()
        saved = version.version(self.paper, exit_code=0)
        for path, old, new in ((self.pdf, b"%PDF-", b"%BAD-"), (self.log, b"Output", b"! fail"),
                               (self.style, b"tracked.sty", b"tracked.STY")):
            with self.subTest(path=path.name):
                original, stat = path.read_bytes(), path.stat()
                changed = original.replace(old, new, 1)
                self.assertNotEqual(changed, original)
                self.assertEqual(len(changed), len(original))
                path.write_bytes(changed)
                os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
                self.assert_refused()
                path.write_bytes(original)
                os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(version.version(self.paper, exit_code=0), saved)
        section = self.paper / "section.tex"
        section.write_bytes(b"New source")
        later = self.pdf.stat().st_mtime + 100
        for path in (section, self.main):
            os.utime(path, (later, later))
            self.assert_refused()
            os.utime(path, (later - 200, later - 200))
        self.assertEqual(version.version(self.paper, exit_code=0), saved)
        self.assertEqual(len(record.read_events(self.paper)), 1)

    def test_a_different_successful_pdf_with_identical_mtime_is_a_new_version(self):
        self.build_output()
        self.assertEqual(version.version(self.paper, exit_code=0)["version"], "v1")
        first, stamp = self.pdf.read_bytes(), self.pdf.stat()
        second = first.replace(b"fixture", b"altered")
        self.assertNotEqual(first, second)
        self.assertEqual(len(first), len(second))
        self.pdf.write_bytes(second)
        os.utime(self.pdf, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assert_refused(1)
        self.assertEqual(version.version(self.paper, exit_code=0)["version"], "v2")
        events = record.read_events(self.paper)
        self.assertEqual([e["commit"] for e in events], [None, None])
        self.assertEqual([e["pdf_sha256"] for e in events], [hashlib.sha256(b).hexdigest() for b in (first, second)])
        self.assertCountEqual([p.read_bytes() for p in (self.paper / ".papertracked/pdfs").iterdir()], [first, second])

    def test_retry_without_a_commit_cannot_duplicate_the_completed_version(self):
        self.build_output()
        original = json.loads(self.pt("version", "--exit-code", "0").stdout)
        after = snapshot(self.paper)
        retry = json.loads(self.pt("version", "--exit-code", "0").stdout)
        self.assertEqual(retry, original)
        self.assertEqual(snapshot(self.paper), after)
        self.assertEqual([e["version"] for e in record.read_events(self.paper)], ["v1"])

    def test_a_reply_only_round_can_legitimately_have_the_same_pdf(self):
        self.build_output()
        version.version(self.paper, exit_code=0)
        page.intake(self.paper, NOTES[:1], "A. Author")
        page.intake(self.paper, NOTES[:1], "agent", {"N1": "The phrase stays."})
        self.assertTrue(self.status()["needs_build"])
        self.assertEqual(version.version(self.paper, exit_code=0)["version"], "v2")
        self.assertFalse(self.status()["needs_build"])


class RealOutputs(PaperCase):
    def setUp(self):
        super().setUp()
        self.env = environment(self.root / "profile")
        self.main.write_bytes(b"\\documentclass{article}\n\\usepackage{tracked}\n"
                              b"\\begin{document}\nA real converted page.\\end{document}\n")

    def command(self, *args):
        return subprocess.run(args, cwd=self.paper, capture_output=True, check=True, env=self.env,
                              stdin=subprocess.DEVNULL, timeout=120)

    def assert_converted(self, result, suffix):
        self.assertIn("Output written on main." + suffix, self.log.read_text(encoding="utf-8", errors="replace"))
        self.assertIn(b"A real converted page.", self.command("pdftotext", "main.pdf", "-").stdout)
        saved = version.version(self.paper, exit_code=result.returncode)
        self.assertEqual((saved["version"], saved["pages"]), ("v1", 1))

    @unittest.skipUnless(all(shutil.which(x) for x in ("latexmk", "xelatex", "pdftotext")),
                         "latexmk, xelatex or pdftotext missing")
    def test_xelatex_can_report_xdv_and_leave_a_valid_pdf(self):
        result = self.command("latexmk", "-norc", "-xelatex", "-halt-on-error", "-interaction=nonstopmode", "main.tex")
        self.assert_converted(result, "xdv")

    @unittest.skipUnless(all(shutil.which(x) for x in ("latex", "dvipdfmx", "pdftotext")),
                         "latex, dvipdfmx or pdftotext missing")
    def test_a_real_dvi_requires_a_successful_conversion(self):
        self.command("latex", "-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode", "main.tex")
        with self.assertRaises(UsageError):
            version.version(self.paper, exit_code=0)
        result = self.command("dvipdfmx", "-o", "main.pdf", "main.dvi")
        self.assert_converted(result, "dvi")

    @unittest.skipUnless(all(shutil.which(x) for x in ("pdflatex", "pdftotext", "pdftoppm")),
                         "pdflatex, pdftotext or pdftoppm missing")
    def test_a_changed_build_clock_can_change_bytes_without_changing_a_word_or_pixel(self):
        def rebuild(epoch):
            self.env["SOURCE_DATE_EPOCH"] = str(epoch)
            done = self.command("pdflatex", "-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode", "main.tex")
            saved = version.version(self.paper, exit_code=done.returncode)
            digest = hashlib.sha256(self.pdf.read_bytes()).hexdigest()
            text = self.command("pdftotext", "main.pdf", "-").stdout
            pixels = self.command("pdftoppm", "-r", "72", "-singlefile", "main.pdf").stdout
            self.assertTrue(pixels.startswith(b"P6"))
            self.assertIn(b"A real converted page.", text)
            return saved, digest, text, hashlib.sha256(pixels).digest()

        original = self.main.read_bytes()
        saved, first, text, raster = rebuild(1700000000)
        self.assertEqual(saved["version"], "v1")
        same, *unchanged = rebuild(1700000000)
        self.assertEqual(unchanged, [first, text, raster])
        self.assertEqual(same, saved)
        changed, second, *appearance = rebuild(1700007200)
        self.assertEqual(appearance, [text, raster])
        self.assertNotEqual(second, first)
        self.assertEqual(self.main.read_bytes(), original)
        self.assertEqual(changed["version"], "v2")
        self.assertEqual([(e["version"], e["pdf_sha256"], e["commit"]) for e in record.read_events(self.paper)],
                         [("v1", first, None), ("v2", second, None)])
        for digest in (first, second):
            saved = self.paper / ".papertracked/pdfs" / (digest + ".pdf")
            self.assertEqual(hashlib.sha256(saved.read_bytes()).hexdigest(), digest)


class Resume(PaperCase):
    def unfinished(self):
        before = snapshot(self.paper)
        self.assertTrue(self.status()["needs_build"])
        with self.assertRaises(UsageError):
            page.seed(self.paper)
        self.pt("seed", refused=True)
        self.assertEqual(snapshot(self.paper), before)

    def rebuilt(self, number):
        # Only the rebuild and version step are repeated. No intake, edits or decisions run here.
        history = record.read_events(self.paper)
        source = self.main.read_bytes()
        self.build_output(pdf=f"%PDF-1.5 test version {number}\n".encode())
        result = json.loads(self.pt("version", "--exit-code", "0").stdout)
        self.assertEqual(result["version"], f"v{number}")
        events = record.read_events(self.paper)
        self.assertEqual(events[:-1], history)
        self.assertEqual(events[-1]["event"], "version")
        self.assertEqual(self.main.read_bytes(), source)
        self.assertFalse(self.status()["needs_build"])
        seeded = page.seed(self.paper)
        self.assertEqual(seeded["counts"]["versions"], number)
        self.assertEqual([p["version"] for p in seeded["pdfs"] if p["on_disk"]],
                         [f"v{i}" for i in range(1, number + 1)])

    def test_setup_round_and_finalize_resume_without_replaying_work(self):
        self.unfinished()
        self.rebuilt(1)
        page.intake(self.paper, NOTES, "A. Author")
        self.unfinished()
        apply.apply(self.paper, ROUND1)
        self.build_output("! Undefined control sequence.")
        with self.assertRaises(UsageError):
            version.version(self.paper, exit_code=0)
        self.unfinished()
        self.rebuilt(2)
        decide.decide(self.paper, DECISIONS, "A. Author")
        with self.assertRaises(UsageError):
            version.version(self.paper, exit_code=1)
        self.unfinished()
        self.rebuilt(3)
        self.assertEqual([r["state"] for r in record.export(self.paper)], ["rejected", "accepted", "undecided"])
        self.assertEqual([e["event"] for e in record.read_events(self.paper)],
                         ["version", "noted", "noted", "proposed", "proposed", "proposed", "version",
                          "decided", "decided", "version"])

    def test_an_edit_without_notes_also_leaves_an_unfinished_round(self):
        self.rebuilt(1)
        apply.apply(self.paper, ROUND1[2:])
        self.unfinished()
        self.rebuilt(2)
