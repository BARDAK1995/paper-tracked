"""apply writes tracked changes, and version checks that the tags have settled."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import EXAMPLE, ORIGINAL, ROUND1, paper_copy, run_pt, snapshot, without_tags  # noqa: E402
from papertracked import UsageError, apply, decide, record, tex, version  # noqa: E402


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


class MultipleSources(Case):
    """A batch across files either agrees with the operation record or leaves the prior bytes in place."""

    def setUp(self):
        super().setUp()
        self.prepare_files()

    def prepare_files(self):
        self.part = self.paper / "part.tex"
        self.main.write_bytes(b"First sentence. Last sentence.\n\\input{part}\n")
        self.part.write_bytes(b"A different paragraph.\r\n")
        record.record_dir(self.paper).mkdir()
        self.edits = [
            {"file": "main.tex", "old": "First", "new": "Opening", "why": "More specific."},
            {"file": "part.tex", "old": "different", "new": "shorter", "why": "State the property."},
            {"file": "main.tex", "old": "Last", "new": "Closing", "why": "Parallel structure."},
        ]
        self.decisions = [{"change": f"C{i}", "decision": action, "via": "chat"}
                          for i, action in enumerate(("accepted", "accepted", "rejected"), 1)]

    def files(self):
        return {p.relative_to(self.paper): p.read_bytes() for p in self.paper.rglob("*") if p.is_file()}

    def propose(self):
        return apply.apply(self.paper, self.edits)

    def finalize(self):
        return decide.decide(self.paper, self.decisions, "A. Author")

    def phases(self):
        yield self.propose
        self.paper = paper_copy(self.tmp / "decisions")
        self.main = self.paper / "main.tex"
        self.prepare_files()
        self.propose()
        yield self.finalize

    def test_interleaved_edits_and_decisions_use_each_files_own_original(self):
        proposed = self.propose()
        self.assertEqual([(e["file"], e["change"]) for e in proposed],
                         [("main.tex", "C1"), ("part.tex", "C2"), ("main.tex", "C3")])
        self.assertEqual(self.main.read_bytes(),
                         b"\\chg{C1}{First}{Opening} sentence. \\chg{C3}{Last}{Closing} sentence.\n\\input{part}\n")
        self.assertEqual(self.part.read_bytes(), b"A \\chg{C2}{different}{shorter} paragraph.\r\n")
        self.assertEqual(decide.check(self.paper), {"pending": ["C1", "C2", "C3"], "problems": []})
        self.finalize()
        self.assertEqual(self.main.read_bytes(), b"Opening sentence. Last sentence.\n\\input{part}\n")
        self.assertEqual(self.part.read_bytes(), b"A shorter paragraph.\r\n")
        self.assertEqual(decide.check(self.paper), {"pending": [], "problems": []})
        events = record.read_events(self.paper)
        self.assertEqual([e["event"] for e in events], ["proposed"] * 3 + ["decided"] * 3)
        self.assertEqual(len({e["op"] for e in events}), 2)
        self.assertEqual([row["state"] for row in record.export(self.paper)], ["accepted", "accepted", "rejected"])

    def test_second_file_failure_rolls_back_earlier_writes(self):
        write = tex.write_source
        for run in self.phases():
            with self.subTest(operation=run.__name__):
                initial = self.files()
                calls = []

                def fail_second(path, text, *, original):
                    calls.append(path)
                    if len(calls) == 2:
                        self.assertNotEqual(calls[0].read_bytes(), initial[calls[0].relative_to(self.paper)])
                        raise PermissionError("second target unavailable")
                    write(path, text, original=original)

                with patch.object(tex, "write_source", fail_second), self.assertRaises((OSError, UsageError)):
                    run()
                self.assertEqual(set(calls), {self.main, self.part})
                self.assertEqual(self.files(), initial)

    def test_author_change_at_the_later_target_survives_and_the_earlier_target_is_restored(self):
        write = tex.write_source
        for run in self.phases():
            with self.subTest(operation=run.__name__):
                expected, calls = self.files(), []

                def edit_second(path, text, *, original):
                    calls.append(path)
                    if len(calls) == 2:
                        key = path.relative_to(self.paper)
                        expected[key] += b"% Concurrent author text.\n"
                        path.write_bytes(expected[key])
                    write(path, text, original=original)

                with patch.object(tex, "write_source", edit_second), self.assertRaises(UsageError):
                    run()
                self.assertEqual(set(calls), {self.main, self.part})
                self.assertEqual(self.files(), expected)

    def test_failed_final_record_write_preserves_a_concurrent_edit_to_a_previously_saved_file(self):
        for run in self.phases():
            with self.subTest(operation=run.__name__):
                expected = self.files()

                def refuse(final, content):
                    for path in (self.main, self.part):
                        self.assertNotEqual(path.read_bytes(), expected[path.relative_to(self.paper)])
                    expected[Path("part.tex")] = b"Author replacement while saving.\r\n"
                    self.part.write_bytes(expected[Path("part.tex")])
                    raise OSError("cannot save the operation")

                with patch.object(record, "save_op", side_effect=refuse) as save, self.assertRaises(UsageError) as error:
                    run()
                save.assert_called_once()
                self.assertIn("part.tex", str(error.exception))
                self.assertEqual(self.files(), expected)

    def test_failed_record_publication_restores_both_sources_and_leaves_no_partial_record(self):
        rename = os.rename
        for run in self.phases():
            with self.subTest(operation=run.__name__):
                expected = self.files()
                reached = []

                def refuse(src, dest):
                    if Path(dest).suffix == ".jsonl":
                        reached.append(dest)
                        raise OSError("record destination unavailable")
                    return rename(src, dest)

                with patch.object(os, "rename", refuse), self.assertRaises((OSError, UsageError)):
                    run()
                self.assertEqual(len(reached), 1)
                self.assertEqual(self.files(), expected)

    def test_an_interrupt_after_record_publication_keeps_the_complete_operation(self):
        save_op = record.save_op

        def interrupt(final, content):
            save_op(final, content)
            raise KeyboardInterrupt()

        for run, pending in ((self.propose, ["C1", "C2", "C3"]), (self.finalize, [])):
            with self.subTest(operation=run.__name__):
                with patch.object(record, "save_op", interrupt), self.assertRaises(KeyboardInterrupt):
                    run()
                self.assertEqual(decide.check(self.paper), {"pending": pending, "problems": []})
                self.assertEqual(len(record.read_events(self.paper)), 3 if pending else 6)

    def test_an_interrupt_as_the_second_source_is_published_restores_both_before_the_record(self):
        write = tex.write_source
        for run in self.phases():
            with self.subTest(operation=run.__name__):
                expected, written = self.files(), []

                def interrupt(path, text, *, original):
                    write(path, text, original=original)
                    written.append(path)
                    if len(written) == 2:
                        raise KeyboardInterrupt()

                with patch.object(tex, "write_source", interrupt), self.assertRaises(KeyboardInterrupt):
                    run()
                self.assertEqual(set(written), {self.main, self.part})
                self.assertEqual(self.files(), expected)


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
        result = run_pt("apply", "--paper", str(self.paper), "--edits", str(EXAMPLE / "fixtures" / "round1.json"))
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

    def test_math_must_hold_whole_delimiters_and_sit_in_one_cell(self):
        self.main.write_bytes(b"\\begin{align}\nu&=\\left[a+b\\right]^{-1}, & v&=w.\n\\end{align}\n"
                              b"\\begin{equation}\nx=\\left[\\begin{aligned}&a\\\\&b\\end{aligned}\\right].\n"
                              b"\\end{equation}\n\\textbf{a&b} c.\n")
        cases = {"left alone": ({"old": "\\left[a+b"}, "partner"),
                 "right alone": ({"old": "a+b\\right]^{-1}"}, "partner"),
                 "two cells": ({"old": "\\left[a+b\\right]^{-1}, & v"}, "one cell"),
                 "outer environment": ({"old": "\\end{align}\n\\begin{equation}"}, "begin")}
        for label, (fields, message) in cases.items():
            with self.subTest(label):
                self.refused([{"file": "main.tex", "new": "x", "why": "w", **fields}], message)
        done = apply.apply(self.paper, [
            {"file": "main.tex", "old": "\\left[a+b\\right]^{-1}", "new": "a+b", "why": "w"},
            {"file": "main.tex", "old": "\\left[\\begin{aligned}&a\\\\&b\\end{aligned}\\right]", "new": "c",
             "why": "An inner environment held whole may be struck through."},
            {"file": "main.tex", "old": "\\textbf{a&b}", "new": "d", "why": "An & inside braces is not a cell."}])
        self.assertEqual([d["change"] for d in done], ["C1", "C2", "C3"])
        self.assertIn("\\chg{C2}{\\left[\\begin{aligned}&a\\\\&b\\end{aligned}\\right]}{c}", self.source())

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
        self.assertEqual(version.version(self.paper, exit_code=0)["version"], "v1")
        self.build_output("Output written on main.pdf (3 pages, 1234 bytes).\n")
        (self.paper / "main.pdf").write_bytes(b"%PDF-1.5 three pages")
        result = version.version(self.paper, exit_code=0)
        self.assertEqual((result["version"], result["pages"]), ("v2", 3))
        self.assertIsNone(record.read_events(self.paper)[-1]["commit"])

    def test_a_log_with_the_tag_warning_is_refused(self):
        self.build_output(f"{version.WARNING}\n(tracked) Rerun to get them right.\n"
                          "Output written on main.pdf (2 pages, 1234 bytes).\n")
        with self.assertRaisesRegex(UsageError, "not settled"):
            version.version(self.paper, exit_code=0)

    def test_errors_are_listed_in_both_forms_of_the_log(self):
        # With -file-line-error a LaTeX error line starts with the file and the line number, not with "! ".
        lines = ["! Undefined control sequence.", "./tracked.sty:84: Package tracked Error: \\chg is already defined.",
                 "C:/paper/main.tex:12: Undefined control sequence.", "./sec:a.tex:20: Undefined control sequence."]
        self.build_output("\n".join(["LaTeX Warning: Reference `x' on page 1 undefined on input line 12.",
                                      "Timeline:12: finished",
                                      "Overfull \\hbox (1.2pt too wide) in paragraph at lines 12--13", *lines,
                                      "Output written on main.pdf (2 pages, 1234 bytes).", ""]))
        with self.assertRaises(UsageError) as refused:
            version.version(self.paper, exit_code=0)
        for line in lines:
            self.assertIn(line, str(refused.exception))
        self.assertEqual(record.read_events(self.paper), [])

    def test_a_warning_and_unrelated_numbers_do_not_reject_a_good_build(self):
        self.build_output("LaTeX Warning: Reference `x' on page 1 undefined on input line 12.\n"
                          "Timeline:12: finished\n"
                          "Overfull \\hbox (1.2pt too wide) in paragraph at lines 12--13\n"
                          "Output written on main.pdf (2 pages, 1234 bytes).\n")
        self.assertEqual(version.version(self.paper, exit_code=0)["errors"], [])

    def test_a_pdf_older_than_the_source_is_refused(self):
        self.build_output("Output written on main.pdf (2 pages, 1234 bytes).\n")
        old = time.time() - 60
        os.utime(self.paper / "main.pdf", (old, old))
        with self.assertRaisesRegex(UsageError, "older than the source"):
            version.version(self.paper, exit_code=0)

    @unittest.skipUnless(shutil.which("latexmk") and shutil.which("pdflatex"), "latexmk or pdflatex is missing")
    def test_apply_then_build_then_version(self):
        self.main.write_text(ORIGINAL.replace("\\usepackage{natbib}\n", "\\usepackage{natbib}\n\\usepackage{tracked}\n"),
                             encoding="utf-8")
        apply.apply(self.paper, ROUND1)
        built = subprocess.run(["latexmk", "-pdf", "-interaction=nonstopmode", "main.tex"], cwd=self.paper,
                               capture_output=True, timeout=600)
        result = version.version(self.paper, exit_code=built.returncode)
        self.assertEqual((result["version"], result["errors"]), ("v1", []))


class JoinedText(Case):
    """Check the text an author would get, including both sides of each edit."""

    def refuse(self, paper, edits, advice):
        before = snapshot(paper)
        with self.assertRaises(UsageError) as caught:
            apply.apply(paper, edits)
        self.assertEqual(snapshot(paper), before)
        self.assertRegex(str(caught.exception), advice)

    def test_unsafe_join_refuses_the_whole_operation_before_writing_either_file(self):
        # Prefix, old, new, suffix. The command can also come from unchanged text.
        cases = [
            ("$p", "=", r"\le", "q$"),
            (r"$p\le", "+", "x", "q$"),
            (r"$p\le", "+", "", "q$"),
            ("Words ", "and so on", r"\ldots", " here."),
            (r"Words \ldots", ",", "", " here."),
            ("Use ", "this", r"\foo", "[note]"),
            ("Use ", "this", r"\foo", "  *"),
            (r"Use \foo", "!", "[note]", "."),
            (r"Use \foo", "!", "", "  *"),
            ("First\n", "Remove me", "", "\nLast"),
            ("First\n  ", "Remove me", "", " \t\nLast"),
            ("$p", "=", r"\le", " q$"),
            (r"\(p", "=", r"\le", r" q\)"),
            ("Use ", r"\foo", r"\bar", "  [a]{text}"),
            ("Use ", r"\foo", r"\bar", "*{text}"),
            (r"Use \TeX  ", "\t", "", "  here."),
            ("Use \\TeX% note\n ", "\t", "", "  here."),
            (r"\foo  ", "\t", "", " [note]"),
            (r"\foo  ", "\t", "", " *"),
            (r"$\alpha  ", ",", "", " q$"),
            ("$\\alpha% note\n  ", ",", "", " q$"),
            (r"Type \verb|$| first ", "and so on", r"\ldots", " here."),
            (r"$\hbox{Words ", "and so on", r"\ldots", " here.}$"),
            (r"\begin{proof}", "Using [5], we get", "[5] gives", r" x.\end{proof}"),
            (r"\item ", "First [1]", "[1]", " shows."),
            ("A\\\\\n", "ref", "[3]", " word"),
            ("co-", "axial", "", "-type"),
            ("a<", "x", "", "<b"),
            ("a,", "x", "", ",b"),
            ("a?", "x", "", chr(96) + "b"),
        ]
        for nl in ("\n", "\r\n"):
            for i, (left, old, new, right) in enumerate(cases):
                with self.subTest(nl=nl, left=left, old=old, new=new, right=right):
                    paper = paper_copy(self.tmp / f"join-{len(nl)}-{i}")
                    (paper / "main.tex").write_bytes(b"First file.\n\\input{part}\n")
                    (paper / "part.tex").write_bytes((left + old + right + "\n").replace("\n", nl).encode())
                    edits = [{"file": "main.tex", "old": "First", "new": "Earlier", "why": "Order."},
                             {"file": "part.tex", "old": old, "new": new, "why": "Shorter."}]
                    self.refuse(paper, edits, r"(?i)line break|newline|end of (?:the )?line" if old == "Remove me"
                                else r"\{\}|(?i:brace|group|widen|include)")

    def test_adjacent_edits_are_checked_together_in_either_order(self):
        # Each edit by itself would be safe. Together they consume the operand,
        # swallow a space, introduce an option or remove all text on the line.
        for i, (source, a, b) in enumerate([
            ("$p=+z$", ("=", r"\le"), ("+", "q")),
            ("Words yet!here", ("yet", r"\ldots"), ("!", " ")),
            ("Use this!now", ("this", r"\foo"), ("!", "[x]")),
            ("First\nAB\nLast", ("A", ""), ("B", "")),
        ]):
            for j, pair in enumerate(((a, b), (b, a))):
                with self.subTest(source=source, pair=pair):
                    paper = paper_copy(self.tmp / f"pair-{i}-{j}")
                    (paper / "main.tex").write_bytes(source.encode())
                    edits = [{"file": "main.tex", "old": old, "new": new, "why": "Revise."} for old, new in pair]
                    self.refuse(paper, edits, r"(?i)line break|newline|end of (?:the )?line" if "\n" in source
                                else r"\{\}|(?i:brace|group|widen|include)")

    def test_supersession_checks_the_new_edge_and_leaves_the_previous_proposal_intact(self):
        self.main.write_bytes(b"$p=q$\n")
        apply.apply(self.paper, [{"file": "main.tex", "old": "=", "new": "<", "why": "Bound."}])
        edit = {"file": "main.tex", "replaces": "C1", "new": r"\le", "why": "Include equality."}
        self.refuse(self.paper, [edit], r"\{\}|(?i:brace|group|widen|include)")

    def test_a_safe_supersession_keeps_the_original_old_text(self):
        self.main.write_bytes(b"$p=q$\n")
        apply.apply(self.paper, [{"file": "main.tex", "old": "=", "new": "<", "why": "Bound."}])
        edit = {"file": "main.tex", "replaces": "C1", "new": r"\le{}", "why": "Include equality."}
        result = apply.apply(self.paper, [edit])
        self.assertEqual(result[0]["superseded"], ["C1"])
        self.assertEqual(self.main.read_bytes(), b"$p\\chg{C2}{=}{\\le{}}q$\n")

    def test_a_safe_pair_must_also_be_safe_when_the_neighbor_is_rejected(self):
        edits = [{"file": "main.tex", "old": "=", "new": r"\le", "why": "Bound."},
                 {"file": "main.tex", "old": "q", "new": "+", "why": "Unary plus."}]
        self.main.write_bytes(b"$p=qz$")
        for i, pair in enumerate((edits, edits[::-1])):
            with self.subTest(pair=pair):
                paper = paper_copy(self.tmp / f"pair-{i}")
                (paper / "main.tex").write_bytes(self.main.read_bytes())
                self.refuse(paper, pair, r"\{\}|(?i:group|both|together)")
        apply.apply(self.paper, [{"file": "main.tex", "old": "=q", "new": r"\le+", "why": "One passage."}])
        decide.decide(self.paper, [{"change": "C1", "decision": "accepted", "via": "chat"}], "Ada")
        self.assertEqual(self.main.read_bytes(), b"$p\\le+z$")

    def test_a_later_edit_must_not_make_a_pending_line_deletion_unsafe(self):
        for nl in ("\n", "\r\n"):
            with self.subTest(nl=nl):
                paper = paper_copy(self.tmp / f"lines-{len(nl)}")
                main = paper / "main.tex"
                source = "Alpha one.\nBeta two.\n\nGamma three.\n"
                main.write_bytes(source.replace("\n", nl).encode())
                apply.apply(paper, [{"file": "main.tex", "old": "Beta two.", "new": "", "why": "Shorter."}])
                edit = {"file": "main.tex", "old": "\n", "after": "Gamma", "new": "", "why": "Join."}
                self.refuse(paper, [edit], r"\bC1\b")
                self.refuse(paper, [{"file": "main.tex", "old": "\n\nGamma", "new": "\nGamma",
                                     "why": "Join."}], r"paragraph")
                decide.decide(paper, [{"change": "C1", "decision": "accepted", "via": "chat"}], "Ada")
                self.assertEqual(main.read_bytes(), source.replace("Beta two.", "").replace("\n", nl).encode())

    def test_a_percent_earlier_in_a_url_needs_a_new_line_before_the_proposal(self):
        prefix = b"See \\url{https://example.org/a%20b}"
        self.main.write_bytes(prefix + b" and this example.\n")
        edits = [{"file": "main.tex", "old": "this", "new": "that", "why": "Refer back."}]
        self.refuse(self.paper, edits, r"(?i)%.*URL.*start a new line")
        self.main.write_bytes(prefix + b"\nand this example.\n")
        apply.apply(self.paper, edits)
        self.assertEqual(self.main.read_bytes(), prefix + b"\nand \\chg{C1}{this}{that} example.\n")

    def test_reading_back_a_damaged_tag_stops_the_entire_batch(self):
        cases = [
            ("A\\footnote{one bad word\n and more} tail.", "bad", "good % check"),
            ("A bad word.", "bad", "good % check"),
            ("A bad word.", "bad", "good\\"),
            ("A % bad word\nSecond.", "bad", "good"),
            ("A\\footnote{one bad% word\n and more} tail.", "bad%", "good"),
        ]
        for nl in ("\n", "\r\n"):
            for i, (source, old, new) in enumerate(cases):
                with self.subTest(nl=nl, source=source, old=old, new=new):
                    paper = paper_copy(self.tmp / f"damage-{i}-{len(nl)}")
                    (paper / "main.tex").write_bytes(b"First file.\n\\input{part}\n")
                    (paper / "part.tex").write_bytes(source.replace("\n", nl).encode())
                    edits = [{"file": "main.tex", "old": "First", "new": "Earlier", "why": "Order."},
                             {"file": "part.tex", "old": old, "new": new, "why": "Change."}]
                    self.refuse(paper, edits, r"(?i)tag|comment|command|brace|escape")

    def test_inserting_a_label_before_the_item_option_is_unsafe(self):
        self.main.write_bytes(b"\\item[1] words.")
        edit = {"file": "main.tex", "before": r"\item", "after": "[1]", "new": "[2]", "why": "Another label."}
        self.refuse(self.paper, [edit], r"\{\}|(?i:option|group)")

    def test_citation_option_requires_the_command_in_both_texts(self):
        self.main.write_bytes(b"See \\cite{a}.")
        edit = {"file": "main.tex", "before": r"\cite", "after": "{a}", "new": "[p.~3]", "why": "Give page."}
        advice = (r"Accept would let \cite read the [ after it. If it should, take \cite and everything "
                  "it reads into both texts. If not, start the new text with {}.")
        self.refuse(self.paper, [edit], re.escape(advice))

    def test_safe_joins_keep_the_exact_accepted_bytes(self):
        cases = [
            (r"See \cite{a}.", r"\cite{a}", r"\cite[p.~3]{a}"),
            (r"\item First", "First", "{}[1] First"),
            ("$p=q$", "=", r"\le{}"),
            ("$p= q$", "= ", "\\le "),
            (r"\(p= q\)", "= ", "\\le "),
            ("and so on here", "and so on", r"\ldots{}"),
            ("First\nRemove\nLast", "Remove\n", ""),
            ("Use this [x]", "this", r"\foo{}"),
            (r"\foo  [a]{text}", r"\foo  [a]", r"\bar  [a]"),
            (r"\foo*{text}", r"\foo*", r"\bar*"),
            (r"\foo  [a]{text}", "[a]", "[b]"),
            (r"Type \verb|$| first and so on here.", "and so on", r"\ldots{}"),
            (r"A\footnote{bad word} tail.", "bad", r"good \% check"),
            ("A bad word.", "bad", "good % check\nindeed"),
            (r"\begin{proof}Using [5], we get x.\end{proof}", "Using [5], we get", "{}[5] gives"),
            ("Words!more", "!", r"\%"),
            ("Words! more", "!", r"\&"),
            ("Words!% comment\nmore", "!", r"\ldots"),
            ("% \\foo\nFirst\n\nLast", "First", "Opening"),
        ]
        for nl in ("\n", "\r\n"):
            for i, (source, old, new) in enumerate(cases):
                with self.subTest(nl=nl, source=source, new=new):
                    paper = paper_copy(self.tmp / f"safe-{len(nl)}-{i}")
                    main = paper / "main.tex"
                    main.write_bytes((source + "\n").replace("\n", nl).encode())
                    apply.apply(paper, [{"file": "main.tex", "old": old, "new": new, "why": "Revise."}])
                    decide.decide(paper, [{"change": "C1", "decision": "accepted", "via": "chat"}], "Ada")
                    self.assertEqual(main.read_bytes(), (source.replace(old, new) + "\n").replace("\n", nl).encode())
                    self.assertEqual(decide.check(paper), {"pending": [], "problems": []})

    def test_deleting_punctuation_can_extend_a_command_separator_over_a_printed_space(self):
        # TeX already skips the gap before the comma. Only the space
        # following it prints, and that space must survive the edit.
        gaps = [" ", "  \t ", "\n", "\t\n  ", "% note\n", " % first\n  % second\n\t"]
        for nl in ("\n", "\r\n"):
            for i, gap in enumerate(gaps):
                with self.subTest(nl=nl, gap=gap):
                    paper = paper_copy(self.tmp / f"gap-{len(nl)}-{i}")
                    left = "Use \\TeX" + gap
                    (paper / "main.tex").write_bytes((left + ", here.\n").replace("\n", nl).encode())
                    edit = {"file": "main.tex", "old": ",", "new": "", "why": "Remove comma."}
                    self.refuse(paper, [edit], r"\{\}|(?i:brace|group|widen|include)")

    def test_ignored_spaces_existing_options_and_math_spaces_remain_safe(self):
        cases = [
            (r"Use \TeX  ", "\t", "here."),
            ("Use \\TeX% note\n ", "\t", "here."),
            (r"\foo  ", "\t", "[note]"),
            (r"\foo  ", "\t", "*"),
            (r"$\alpha  ", ", ", "q$"),
            ("$\\alpha% note\n  ", ", ", "q$"),
            (r"Use \%  ", ",", " here."),
        ]
        for i, (left, old, right) in enumerate(cases):
            with self.subTest(left=left, old=old, right=right):
                paper = paper_copy(self.tmp / f"ignored-{i}")
                main = paper / "main.tex"
                main.write_bytes((left + old + right).encode())
                apply.apply(paper, [{"file": "main.tex", "old": old, "new": "", "why": "Trim."}])
                self.assertEqual(without_tags(tex.read_source(main), "new"), left + right)
                self.assertEqual(decide.check(paper), {"pending": ["C1"], "problems": []})


if __name__ == "__main__":
    unittest.main()
