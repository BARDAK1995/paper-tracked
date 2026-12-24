"""An author's source, decisions and independent operation files must agree before an edit."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TESTS, run_pt, snapshot  # noqa: E402
from isolated import environment  # noqa: E402
from papertracked import UsageError, apply, decide, local, macros, page, record, setup, tex, version  # noqa: E402
from test_desk import event  # noqa: E402
from test_record import at, decided, noted, proposed  # noqa: E402

TAIL = " 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ outstanding final sentence."
TEXT = ("\\documentclass{article}\n\\begin{document}\nAlpha" + TAIL + "\n\\end{document}\n")
OLD = (TESTS / "fixtures/tracked-v0.1.2.sty").read_bytes()


def edit(old="Alpha", new="Gamma", **extra):
    row = {"file": "main.tex", "new": new, "why": "Requested by the author.", **extra}
    if old is not None:
        row["old"] = old
    return row


def choice(change="C1", decision="accepted"):
    return {"change": change, "decision": decision, "via": "chat"}


def build(paper, content=b"%PDF-1.5 test paper\n"):
    (paper / "main.pdf").write_bytes(content)
    (paper / "main.log").write_bytes(b"Output written on main.pdf (1 page, 1100 bytes).\n")
    return version.version(paper, exit_code=0)


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pt-integrity-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def paper(self, name="paper", host="claude"):
        paper = self.root / name
        paper.mkdir()
        (paper / "main.tex").write_bytes(TEXT.encode())
        setup.setup(paper, "heat", "main.tex", "pdflatex main.tex", False, desk="local" if host == "codex" else "hosted")
        with local.exclusive(paper, "record"):
            pass
        return paper

    def refuse(self, paper, call, *args, **kwargs):
        before = snapshot(paper)
        try:
            with self.assertRaises(UsageError) as error:
                call(paper, *args, **kwargs)
        finally:
            self.assertEqual(snapshot(paper), before)
        return str(error.exception)


def source_pair(before, after):
    def digest(data):
        return sha256(data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")).hexdigest()
    return {"before": digest(before), "after": digest(after)}


def older_copy(case, paper, step, *, name="main.tex", pending=(), other=()):
    """An older file is a separate diagnostic, even if a settled tag reappears."""
    before = snapshot(paper)
    result = decide.check(paper)
    case.assertEqual(snapshot(paper), before)
    case.assertEqual(result["pending"], list(pending))
    problems = result["problems"]
    case.assertEqual(len(problems), 1 + len(other), problems)
    message, = [s for s in problems if "older" in s.lower()]
    case.assertIn(name, message)
    case.assertIn(step["op"], message)
    case.assertIn(step["op"].split("-")[0], message.lower())
    case.assertIn(step["date"].replace("T", " "), message.replace("T", " "))
    case.assertRegex(message.lower(), r"copy|version")
    case.assertRegex(message.lower(), r"later|newer|subsequent")
    case.assertRegex(message.lower(), r"miss|absent|lack|lost|without|not (?:in|present|include)")
    for token in other:
        case.assertTrue(any(token in s for s in problems if s != message), problems)
    return result


class SourceHistory(Case):
    def test_older_copy_loses_a_change_accepted_after_its_tag_moved(self):
        p = self.paper()
        main, part = p / "main.tex", p / "results.tex"
        sentence = b"The flame is blue."
        main.write_bytes(main.read_bytes().replace(("Alpha" + TAIL).encode(),
                                                  b"Intro. " + sentence + br"\input{results}"))
        part.write_bytes(b"")
        apply.apply(p, [edit("Intro", "Overview")])
        decide.decide(p, [choice()], "Author")
        saved = main.read_bytes()
        self.assertIn(b"Overview. The flame is blue.", saved)
        main.write_bytes(saved.replace(sentence, b""))
        part.write_bytes(sentence)
        apply.apply(p, [edit("blue", "amber", file="results.tex")])
        marked = part.read_bytes()
        self.assertEqual(marked, br"The flame is \chg{C2}{blue}{amber}.")
        main.write_bytes(saved.replace(sentence, marked))
        part.write_bytes(b"")
        result = decide.decide(p, [choice("C2")], "Author")
        self.assertEqual(result, [{"change": "C2", "decision": "accepted", "file": "main.tex"}])
        self.assertEqual(main.read_bytes(), saved.replace(b"blue", b"amber"))
        self.assertEqual(part.read_bytes(), b"")
        self.assertEqual(decide.check(p), {"pending": [], "problems": []})
        main.write_bytes(saved)
        older_copy(self, p, record.raw_events(p)[-1])

    def test_older_copy_loses_a_moved_accepted_passage_after_an_unrelated_rejection(self):
        p = self.paper()
        main, part = p / "main.tex", p / "results.tex"
        main.write_bytes(main.read_bytes().replace(("Alpha" + TAIL).encode(), br"Intro. \input{results}"))
        part.write_bytes(b"The flame is blue.")
        apply.apply(p, [edit("Intro", "Overview")])
        decide.decide(p, [choice()], "Author")
        saved = main.read_bytes()
        apply.apply(p, [edit("blue", "amber", file="results.tex")])
        decide.decide(p, [choice("C2")], "Author")
        self.assertEqual(part.read_bytes(), b"The flame is amber.")
        moved = saved.replace(b"Overview.", b"Overview. " + part.read_bytes())
        main.write_bytes(moved)
        part.write_bytes(b"")
        apply.apply(p, [edit("Overview", "Summary")])
        decide.decide(p, [choice("C3", "rejected")], "Author")
        self.assertEqual(main.read_bytes(), moved)
        self.assertEqual(decide.check(p), {"pending": [], "problems": []})
        main.write_bytes(saved)
        older_copy(self, p, record.raw_events(p)[-1])

    def test_check_reports_the_older_copy_before_the_missing_tag(self):
        p = self.paper()
        main = p / "main.tex"
        saved = main.read_bytes()
        apply.apply(p, [edit()])
        main.write_bytes(saved)
        result = older_copy(self, p, record.raw_events(p)[-1], other=["C1"])
        first, second = result["problems"]
        self.assertIn("older copy of main.tex", first)
        self.assertIn("C1 is undecided", second)
        self.assertIn("tag is gone", second)

    def test_check_explains_how_to_replace_a_decided_tag_in_a_restored_copy(self):
        p = self.paper()
        main = p / "main.tex"
        original = main.read_bytes()
        apply.apply(p, [edit()])
        marked = main.read_bytes()
        decide.decide(p, [choice()], "Author")
        self.assertEqual(main.read_bytes(), original.replace(b"Alpha", b"Gamma"))
        main.write_bytes(marked)
        events = record.raw_events(p)
        result = older_copy(self, p, events[-1], pending=["C1"], other=["C1"])
        message, = [s for s in result["problems"] if "C1" in s]
        self.assertIn("C1 is accepted", message)
        self.assertIn("Put the text you want by hand in place of the tag", message)
        self.assertIn("keep every word after it", message)
        main.write_bytes(marked.replace(br"\chg{C1}{Alpha}{Gamma}", b"Gamma"))
        self.assertEqual(main.read_bytes(), original.replace(b"Alpha", b"Gamma"))
        self.assertEqual(decide.check(p), {"pending": [], "problems": []})
        self.assertEqual(record.raw_events(p), events)

    def test_decision_records_the_hand_settled_file_without_rewriting_it_or_claiming_other_files(self):
        p = self.paper()
        part, gone = "sections/one.tex", "sections/two.tex"
        path, main = p / part, p / "main.tex"
        path.parent.mkdir()
        original = b"Bravo.\r\nCharlie.\r\n"
        path.write_bytes(original)
        (p / gone).write_bytes(b"Delta.")
        (p / "unrelated.tex").write_bytes(b"Nothing to decide.")
        apply.apply(p, [edit("Bravo", "First", file=part), edit("Charlie", "Second", file=part),
                        edit("Delta", "Third", file=gone), edit()])
        tagged = path.read_bytes()
        path.write_bytes(original)
        (p / gone).unlink()
        before = snapshot(p)
        inode = path.stat().st_ino
        marked = main.read_bytes()
        decide.decide(p, [choice(c, "rejected") for c in ("C1", "C2", "C3", "C4")], "Author")
        self.assertEqual(path.stat().st_ino, inode)
        self.assertEqual(snapshot(p)[part], before[part])
        self.assertFalse((p / gone).exists())
        self.assertEqual(main.read_bytes(), marked.replace(rb"\chg{C4}{Alpha}{Gamma}", b"Alpha"))
        first, *rest = record.raw_events(p)[-4:]
        self.assertEqual(first.get("sources"), {part: source_pair(original, original),
                                                "main.tex": source_pair(marked, main.read_bytes())})
        for row in rest:
            self.assertNotIn("sources", row)
        self.assertEqual(decide.check(p), {"pending": [], "problems": []})
        path.write_bytes(tagged)
        older_copy(self, p, first, name=part, pending=["C1", "C2"], other=["C1", "C2"])

    def test_each_batch_records_whole_files_once_on_the_first_row(self):
        p = self.paper()
        main, part = "main.tex", "sections/one.tex"
        (p / part).parent.mkdir()
        (p / part).write_bytes("One caf\u00e9.\r\nTwo.\r\n".encode())
        (p / "unused.tex").write_bytes(b"Untouched.\n")

        def texts():
            return {name: (p / name).read_bytes() for name in (main, part)}

        start = texts()
        apply.apply(p, [edit(), edit("One", "First", file=part), edit("Two", "Second", file=part)])
        marked = texts()
        decide.decide(p, [choice("C2"), choice("C1"), choice("C3", "rejected")], "Author")
        end = texts()
        self.assertEqual(end[part], "First caf\u00e9.\r\nTwo.\r\n".encode())
        self.assertEqual(end[main], start[main].replace(b"Alpha", b"Gamma"))
        self.assertEqual(decide.check(p), {"pending": [], "problems": []})
        proposal, decision = record.operation_files(p)
        for op, before, after in ((proposal, start, marked), (decision, marked, end)):
            with self.subTest(op=op.name):
                first, second, third = map(json.loads, op.read_bytes().splitlines())
                self.assertEqual(first.get("sources"), {n: source_pair(before[n], after[n]) for n in before})
                for row in (second, third):
                    self.assertNotIn("sources", row)

    def test_original_and_intermediate_versions_reappear_with_either_line_ending(self):
        for crlf in (False, True):
            for intermediate in (False, True):
                with self.subTest(crlf=crlf, intermediate=intermediate):
                    p = self.paper(str(crlf) + str(intermediate))
                    path = p / "main.tex"
                    start = path.read_bytes()
                    apply.apply(p, [edit()])
                    marked = path.read_bytes()
                    self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
                    decide.decide(p, [choice()], "Author")
                    step = record.raw_events(p)[-1]
                    end = path.read_bytes()
                    if crlf:
                        path.write_bytes(end.replace(b"\n", b"\r\n"))
                    self.assertEqual(decide.check(p), {"pending": [], "problems": []})
                    prior = marked if intermediate else start
                    path.write_bytes(prior.replace(b"\n", b"\r\n") if crlf else prior)
                    tags = ["C1"] if intermediate else []
                    result = older_copy(self, p, step, pending=tags, other=tags)
                    before = snapshot(p)
                    check = run_pt("check", "--paper", str(p))
                    self.assertEqual(check.returncode, 1, check.stderr)
                    self.assertEqual(json.loads(check.stdout), result)
                    for command in ("status", "export", "repair"):
                        read = run_pt(command, "--paper", str(p))
                        self.assertEqual(read.returncode, 0, read.stderr)
                        self.assertNotIn("older copy", read.stdout.lower())
                    self.assertEqual(snapshot(p), before)

    def test_only_the_reverted_file_reports_its_own_latest_step(self):
        p = self.paper()
        part = "sections/one.tex"
        path = p / part
        path.parent.mkdir()
        path.write_bytes(b"First line.\r\nBravo.\r\n")
        apply.apply(p, [edit("Bravo", "Revised", file=part)])
        decide.decide(p, [choice()], "Author")
        step = record.raw_events(p)[-1]
        apply.apply(p, [edit()])
        decide.decide(p, [choice("C2")], "Author")
        path.write_bytes(b"First line.\nBravo.\n")
        older_copy(self, p, step, name=part)
        # An older copy by itself is advice. The tags still agree with the record.
        self.assertEqual(build(p)["version"], "v1")
        older_copy(self, p, step, name=part)
        path.write_bytes(path.read_bytes() + b"% edited after restoration\n")
        self.assertEqual(decide.check(p), {"pending": [], "problems": []})

    def test_an_intentional_restoration_can_start_a_round_and_rejection_is_current(self):
        p = self.paper()
        path = p / "main.tex"
        start = path.read_bytes()
        apply.apply(p, [edit()])
        decide.decide(p, [choice()], "Author")
        accepted = path.read_bytes()
        step = record.raw_events(p)[-1]
        path.write_bytes(start)
        older_copy(self, p, step)
        apply.apply(p, [edit(new="Delta")])
        proposal = record.raw_events(p)[-1]
        self.assertEqual(proposal["sources"], {"main.tex": source_pair(start, path.read_bytes())})
        self.assertEqual(decide.check(p), {"pending": ["C2"], "problems": []})
        decide.decide(p, [choice("C2", "rejected")], "Author")
        self.assertEqual(path.read_bytes(), start)
        self.assertEqual(decide.check(p), {"pending": [], "problems": []})
        # Only a prior after-image, never the input of another step.
        path.write_bytes(accepted)
        older_copy(self, p, record.raw_events(p)[-1])

    def test_a_rejected_edit_alone_does_not_make_the_restored_original_stale(self):
        p = self.paper()
        path = p / "main.tex"
        start = path.read_bytes()
        apply.apply(p, [edit()])
        decide.decide(p, [choice(decision="rejected")], "Author")
        self.assertEqual(path.read_bytes(), start)
        self.assertEqual(decide.check(p), {"pending": [], "problems": []})

    def test_old_format_two_rows_do_not_imply_source_history(self):
        p = self.paper()
        record.write_op(p, "apply", "agent", [proposed(1, before="Alpha", after="Gamma")])
        record.write_op(p, "decide", "Author", [decided(1, text="Gamma")])
        self.assertTrue(all("sources" not in row for row in record.raw_events(p)))
        self.assertEqual(record.paper_settings(p)["record_format"], 2)
        self.assertEqual(decide.check(p), {"pending": [], "problems": []})
        self.assertEqual(record.export(p)[0]["state"], "accepted")

    def test_a_pending_014_proposal_survives_upgrade_and_the_first_decision_records_its_input(self):
        p = self.paper()
        folder = p / ".papertracked"
        settings = dict(record.paper_settings(p), record_format=1)
        del settings["desk"]
        (folder / "paper.json").write_bytes(json.dumps(settings).encode())
        (folder / ".gitignore").write_bytes(b"work/\npage.html\n")
        # 0.1.4 shipped the same macro bytes as 0.1.3.
        style = (TESTS / "fixtures/tracked-v0.1.3.sty").read_bytes()
        (p / "tracked.sty").write_bytes(style)
        path = p / "main.tex"
        tag = r"\chg{C1}{Alpha}{Gamma}"
        tagged = path.read_bytes().replace(b"Alpha", tag.encode())
        path.write_bytes(tagged)
        event = proposed(1, before="Alpha", after="Gamma", after_tex=tag, line=4, tool="0.1.4")
        op, text = record.make_op(p, "apply", "agent", [event])
        op.write_bytes(text.encode())
        self.assertEqual(record.paper_settings(p)["record_format"], 1)
        raw = op.read_bytes()
        self.assertNotIn("sources", json.loads(raw))
        self.assertEqual(json.loads(raw)["tool"], "0.1.4")
        self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
        macros.Macros(p).begin(sha256(style).hexdigest())
        (p / "main.pdf").write_bytes(b"%PDF-1.5 rebuilt\n")
        (p / "main.log").write_bytes(b"Output written on main.pdf (1 page, 1100 bytes).\n")
        self.assertEqual(version.finish_upgrade(p, 0)["macros"], "current")
        self.assertEqual(record.paper_settings(p)["record_format"], 2)
        decide.decide(p, [choice()], "Author")
        self.assertEqual(op.read_bytes(), raw)
        self.assertEqual(decide.check(p), {"pending": [], "problems": []})
        path.write_bytes(tagged)
        older_copy(self, p, record.raw_events(p)[-1], pending=["C1"], other=["C1"])


class PaperInputs(Case):
    def test_setup_checks_every_source_once_before_writing_and_names_the_bad_file(self):
        for name in ("main.tex", "template/unused.tex"):
            with self.subTest(name=name):
                p = self.root / Path(name).stem
                (p / "template").mkdir(parents=True)
                (p / "main.tex").write_bytes(TEXT.encode())
                (p / "template/unused.tex").write_bytes(b"% old draft\n")
                (p / "template/notes.txt").write_bytes(b"caf\xe9")
                bad = p / name
                bad.write_bytes(bad.read_bytes() + b"% caf\xe9")
                before = snapshot(p)
                result = run_pt("setup", "--paper", p, "--main", "main.tex", "--name", "heat",
                                "--build", "pdflatex main.tex", "--commit-rounds", "no")
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertEqual(snapshot(p), before)
                self.source_error(result.stderr, name)
                with self.assertRaises(UsageError) as problem:
                    tex.read_source(bad)
                self.source_error(str(problem.exception), name)
        p = self.root / "valid"
        (p / "chapters").mkdir(parents=True)
        (p / "main.tex").write_bytes(TEXT.encode())
        (p / "chapters/sub.tex").write_bytes("caf\u00e9".encode())
        (p / "other.tex").write_bytes(b"")
        with patch.object(tex, "read_source", wraps=tex.read_source) as read:
            setup.setup(p, "heat", "main.tex", "pdflatex main.tex", False)
        self.assertCountEqual([c.args[0] for c in read.call_args_list], tex.source_files(p))

    def source_error(self, message, name):
        self.assertIn(name, message.replace("\\", "/"))
        self.assertIn("UTF-8", message)
        self.assertRegex(message.lower(), r"save|convert")
        self.assertRegex(message.lower(), r"move.*(?:out|elsewhere)")
        self.assertNotIn("Traceback", message)

    def test_a_new_bad_source_stops_the_round_without_partial_changes(self):
        p = self.paper()
        apply.apply(p, [edit()])
        (p / "bad.tex").write_bytes(b"caf\xe9")
        for call, args in ((apply.apply, ([edit("outstanding", "last")],)),
                           (decide.decide, ([choice()], "Author"))):
            with self.subTest(command=call.__name__):
                self.source_error(self.refuse(p, call, *args), "bad.tex")
        before = snapshot(p)
        result = run_pt("check", "--paper", p)
        self.assertEqual(snapshot(p), before)
        self.assertEqual(result.returncode, 1, result.stderr)
        problem, = json.loads(result.stdout)["problems"]
        self.source_error(problem, "bad.tex")

    def test_json_files_accept_a_leading_utf8_mark_and_name_wrong_encodings(self):
        p = self.paper()
        build(p)
        note = noted(1)
        del note["event"]
        for name, payload, args in (("present.json", {}, ["seed", "--page"]),
                                    ("notes.json", [note], ["intake", "--by", "Author", "--notes"]),
                                    ("edits.json", [edit()], ["apply", "--edits"]),
                                    ("decisions.json", [choice()], ["decide", "--by", "Author", "--decisions"])):
            for encoding in ("utf-16", "utf-8-sig"):
                with self.subTest(name=name, encoding=encoding):
                    path = self.root / name
                    path.write_bytes(json.dumps(payload).encode(encoding))
                    before = snapshot(p)
                    result = run_pt(*args, path, "--paper", p)
                    if encoding == "utf-8-sig":
                        self.assertEqual(result.returncode, 0, result.stderr)
                    else:
                        self.assertEqual(result.returncode, 2)
                        self.encoding_error(result.stderr, path)
                        self.assertEqual(snapshot(p), before)
        listing = self.root / "events.jsonl"
        entry = event(2, "decision", "C1", decision="rejected")
        listing.write_bytes(json.dumps(entry).encode() + b"\n")
        settings = p / ".papertracked/paper.json"
        op = record.operation_files(p)[0]
        for path, args in ((settings, ["status"]), (op, ["status"]), (listing, ["fold", "--events", listing])):
            original = path.read_bytes()
            for encoding in ("utf-8-sig", "utf-16"):
                with self.subTest(name=path.name, encoding=encoding):
                    path.write_bytes(original.decode().encode(encoding))
                    before = snapshot(p)
                    result = run_pt(*args, "--paper", p)
                    self.assertEqual(snapshot(p), before)
                    if encoding == "utf-8-sig":
                        self.assertEqual(result.returncode, 0, result.stderr)
                        if path != listing:
                            self.assertEqual(json.loads(result.stdout)["last_version"], "v1")
                    else:
                        self.assertEqual(result.returncode, 2)
                        self.encoding_error(result.stderr, path)
            path.write_bytes(original)
        listing.write_bytes(listing.read_bytes() + json.dumps(entry).encode("utf-8-sig"))
        with self.assertRaises(UsageError):
            page.read_listing(listing)

    def encoding_error(self, message, path):
        self.assertIn(path.name, message)
        self.assertIn("UTF-8", message)
        self.assertNotIn("Traceback", message)

    def test_duplicate_source_diagnostic_explains_how_to_keep_only_one_copy(self):
        p = self.paper()
        apply.apply(p, [edit()])
        duplicate = p / "draft.tex"
        shutil.copyfile(p / "main.tex", duplicate)
        problem, = decide.check(p)["problems"]
        for message in (problem, self.refuse(p, decide.decide, [choice()], "Author"),
                        self.refuse(p, apply.apply, [edit("outstanding", "last")])):
            for name in ("C1", "main.tex", "draft.tex"):
                self.assertIn(name, message)
            low = message.lower()
            self.assertRegex(low, r"(?:only one|one copy)")
            self.assertRegex(low, r"move.*out")
            self.assertRegex(low, r"rename.*\.tex")
        duplicate.rename(p / "draft.tex.bak")
        self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})

    def test_independent_c1_tags_in_two_live_sources_require_both_files_and_a_record_check(self):
        p = self.paper()
        main = p / "main.tex"
        main.write_bytes(main.read_bytes().replace(TAIL.encode(), b".\n\\input{sec}"))
        (p / "sec.tex").write_bytes(b"Bravo.\n")
        other = shutil.copytree(p, self.root / "other")
        apply.apply(p, [edit()])
        apply.apply(other, [edit("Bravo", "Delta", file="sec.tex")])
        for copy in (p, other):
            self.assertEqual(decide.check(copy), {"pending": ["C1"], "problems": []})

        # Join the two independent edits and both operations, keeping the original input.
        first, = record.operation_files(p)
        second, = record.operation_files(other)
        self.assertNotEqual(first.name, second.name)
        shutil.copyfile(second, p / second.relative_to(other))
        shutil.copyfile(other / "sec.tex", p / "sec.tex")
        self.assertIn(br"\chg{C1}{Alpha}{Gamma}", main.read_bytes())
        self.assertIn(br"\chg{C1}{Bravo}{Delta}", (p / "sec.tex").read_bytes())

        refusal = self.refuse(p, decide.decide, [choice()], "Author")
        before = snapshot(p)
        problems = decide.check(p)["problems"]
        self.assertEqual(snapshot(p), before)
        conflict, = [s for s in problems if "conflicting proposed id" in s.lower()]
        for token in ("C1", first.stem, second.stem, "papertracked repair"):
            self.assertIn(token, conflict)
        duplicate, = [s for s in problems if s != conflict]
        for message in (refusal, duplicate):
            for token in ("C1", "main.tex", "sec.tex"):
                self.assertIn(token, message)
            self.assertRegex(message.lower(), r"keep both.*papertracked check")
            self.assertRegex(message.lower(), r"if .*conflicting id.*papertracked repair")

    def test_version_refuses_the_same_tag_errors_as_check_before_saving_any_pdf(self):
        tag = rb"\chg{C1}{Alpha}{Gamma}"
        for i, replacement in enumerate((tag.replace(b"Alpha", b"Altered"), tag.replace(b"Gamma", b"Override"),
                                         b"% " + tag, tag + tag, tag[:-1], b"Alpha", tag.replace(b"C1", b"C9"))):
            with self.subTest(replacement=replacement):
                p = self.paper(str(i))
                build(p)
                apply.apply(p, [edit()])
                path = p / "main.tex"
                marked = path.read_bytes()
                self.assertIn(tag, marked)
                path.write_bytes(marked.replace(tag, replacement))
                problems = [s for s in decide.check(p)["problems"] if "older copy" not in s.lower()]
                self.assertTrue(problems)
                (p / "main.pdf").write_bytes(b"%PDF-1.5 changed\n")
                (p / "main.log").write_bytes(b"Output written on main.pdf (1 page, 1100 bytes).\n")
                before = snapshot(p)
                result = run_pt("version", "--paper", p, "--exit-code", "0")
                self.assertEqual(result.returncode, 2, result.stdout)
                for problem in problems:
                    self.assertIn(problem, result.stderr)
                self.assertEqual(snapshot(p), before)
                path.write_bytes(marked)
                self.assertEqual(build(p)["version"], "v2")

    def test_missing_pdf_message_locates_both_outputs_beside_the_nested_main(self):
        p = self.root / "paper"
        sub = p / "tex"
        sub.mkdir(parents=True)
        (sub / "main.tex").write_bytes(TEXT.encode())
        setup.setup(p, "heat", "tex/main.tex", "latexmk -pdf tex/main.tex", False)
        (p / "main.pdf").write_bytes(b"%PDF-1.5 example")
        (p / "main.log").write_bytes(b"Output written on main.pdf (1 page, 100 bytes).\n")
        message = self.refuse(p, version.version, exit_code=0)
        self.assertIn("main.tex", message)
        self.assertRegex(message.lower(), r"build.*(?:write|put|place|save).*pdf.*log.*(?:folder|directory|beside)")
        for suffix in ("pdf", "log"):
            (p / ("main." + suffix)).rename(sub / ("main." + suffix))
        self.assertEqual(version.version(p, exit_code=0)["version"], "v1")


class DecisionIntegrity(Case):
    @unittest.skipUnless(shutil.which("pdflatex") and shutil.which("pdftotext"), "pdfLaTeX and pdftotext are required")
    def test_a_command_cannot_consume_the_tag_after_one_backslash_but_a_line_break_can_precede_it(self):
        env = environment(self.root / "profile")

        def render(folder):
            for _ in range(2):
                result = subprocess.run(["pdflatex", "-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode",
                                         "main.tex"], cwd=folder, env=env, capture_output=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout[-1000:])
            pdf = subprocess.run(["pdftotext", "-layout", "main.pdf", "-"], cwd=folder, env=env,
                                 check=True, capture_output=True, timeout=30)
            return pdf.stdout.decode("utf-8").split()

        for slashes in (1, 2):
            with self.subTest(slashes=slashes):
                p = self.paper(str(slashes))
                path = p / "main.tex"
                source = path.read_bytes().replace(("Alpha" + TAIL).encode(),
                                                   b"Words " + b"\\" * slashes + b"LaTeX{} more.")
                path.write_bytes(source)
                before = render(p)
                self.assertNotIn("C1", before)
                edits = [edit("LaTeX", "Typesetting")]
                if slashes == 1:
                    self.refuse(p, apply.apply, edits)
                    self.assertEqual(record.read_events(p), [])
                else:
                    apply.apply(p, edits)
                    self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
                    words = render(p)
                    self.assertIn("C1", words)
                    self.assertIn("Words LaTeX Typesetting more.", " ".join(words))
                    self.assertNotIn("chg", " ".join(words))
                    decide.decide(p, [choice("C1", "rejected")], "Author")
                self.assertEqual(path.read_bytes(), source)
                self.assertEqual(decide.check(p), {"pending": [], "problems": []})
                self.assertEqual(render(p), before)

    def test_a_batch_must_leave_each_new_and_existing_tag_readable_and_removable(self):
        # A character at the edge of an argument can consume the generated closing brace.
        for mode in ("single", "between", "batch"):
            for label, passage, middle in (
                ("new-comment", "Alpha", edit("Alpha", "Gamma%")),
                ("old-comment", "Alpha%\n", edit("Alpha%", "Gamma")),
                ("new-escape", "Alpha", edit("Alpha", "Gamma\\")),
                ("old-escape", "Alpha\\", edit("Alpha\\", "Gamma")),
                ("insert", "% Alpha\n", edit("", "Gamma", before="% ", after="Alpha")),
                ("inside", "% Alpha\n", edit("Alpha", "Gamma")),
            ):
                with self.subTest(mode=mode, case=label):
                    p = self.paper(mode + label)
                    main = p / "main.tex"
                    source = main.read_bytes().replace(b"Alpha", ("Left " + passage + " Right").encode())
                    main.write_bytes(source)
                    left, right = edit("Left", "Before"), edit("Right", "After")
                    pending = []
                    if mode == "between":
                        apply.apply(p, [left, right])
                        pending = ["C1", "C2"]
                    batch = [left, middle, right] if mode == "batch" else [middle]
                    self.refuse(p, apply.apply, batch)
                    self.assertEqual(decide.check(p), {"pending": pending, "problems": []})
                    if pending:
                        decide.decide(p, [choice(c, "rejected") for c in pending], "Author")
                    self.assertEqual(main.read_bytes(), source)

    def test_paired_escapes_parse_in_old_tags_but_new_edits_cannot_swallow_a_forced_break(self):
        old, new = r"Alpha\\", r"Gamma\\"
        before, after = r"\chg{C1}{Left}{Before} ", r" \chg{C2}{Right}{After}"
        source = before + old + after
        start = len(before)
        proposal = tex.Revision.proposal(start, start + len(old), "C3", old, new)
        result = tex.revise(source, tex.find_tags(source), [proposal])
        self.assertEqual(result, before + r"\chg{C3}{Alpha\\}{Gamma\\}" + after)
        left, middle, right = tex.find_tags(result)
        self.assertEqual((left.id, middle.id, middle.old, middle.new, right.id), ("C1", "C3", old, new, "C2"))
        restored = tex.revise(result, [left, middle, right], [tex.Revision(middle.start, middle.end, middle.old)])
        self.assertEqual(restored, source)
        p = self.paper()
        path = p / "main.tex"
        path.write_bytes(path.read_bytes().replace(b"Alpha", old.encode()))
        self.refuse(p, apply.apply, [edit(old, new)])

    def test_escaped_characters_and_terminated_comments_round_trip_between_other_tags(self):
        for i, (old, new) in enumerate(((r"Alpha\%", r"Gamma\%"),
                                        ("Alpha%\nBeta", "Gamma%\nDelta"), ("Alpha", "Gamma"))):
            with self.subTest(old=old):
                p = self.paper(str(i))
                main = p / "main.tex"
                original = main.read_bytes().replace(b"Alpha", ("Left " + old + " Right").encode())
                main.write_bytes(original)
                sides = [edit("Left", "Before"), edit("Right", "After")]
                apply.apply(p, sides)
                surrounding = main.read_bytes()
                apply.apply(p, [edit(old, new)])
                self.assertEqual(decide.check(p), {"pending": ["C1", "C2", "C3"], "problems": []})
                result, = decide.decide(p, [choice("C3", "rejected")], "Author")
                self.assertEqual(result["file"], "main.tex")
                self.assertEqual(main.read_bytes(), surrounding)
                self.assertEqual(decide.check(p), {"pending": ["C1", "C2"], "problems": []})
                decide.decide(p, [choice(c, "rejected") for c in ("C1", "C2")], "Author")
                self.assertEqual(main.read_bytes(), original)
                self.assertEqual(decide.check(p), {"pending": [], "problems": []})

    def test_a_new_change_cannot_inject_a_tag_in_a_batch(self):
        p = self.paper()
        for replacement in (r"Inside \chg{C4}{right}{left}", r"\chg {C8}{one}{two}", r"\chg"):
            with self.subTest(replacement=replacement):
                self.refuse(p, apply.apply, [edit("sentence", "line"), edit(new=replacement)])
        apply.apply(p, [edit(new=r"\chgroup{Gamma}")])
        self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})

    def test_nested_pending_tags_in_either_argument_stop_before_a_write(self):
        for side in ("old", "new"):
            with self.subTest(side=side):
                p = self.paper(side)
                main = p / "main.tex"
                original = main.read_bytes()
                apply.apply(p, [edit(), edit("sentence", "line")])
                inner = rb"\chg{C2}{sentence}{line}"
                tag = (rb"\chg{C1}{" + inner + rb"}{Gamma}" if side == "old" else
                       rb"\chg{C1}{Alpha}{Inside " + inner + b"}")
                main.write_bytes(original.replace(b"Alpha", tag))
                self.assertEqual([e["change"] for e in record.read_events(p)], ["C1", "C2"])
                before = snapshot(p)
                with self.subTest(operation="check"):
                    self.assertTrue(decide.check(p)["problems"])
                    self.assertEqual(snapshot(p), before)
                with self.subTest(operation="both"):
                    self.refuse(p, decide.decide, [choice("C1", "rejected"), choice("C2")], "Author")
                with self.subTest(operation="inner"):
                    self.refuse(p, decide.decide, [choice("C2")], "Author")
                with self.subTest(operation="apply"):
                    self.refuse(p, apply.apply, [edit("outstanding", "remaining")])
                self.assertTrue(main.read_bytes().endswith((TAIL + "\n\\end{document}\n").encode()))

    def test_orphan_and_previously_decided_tags_cannot_be_settled_or_superseded(self):
        for status in ("orphan", "accepted", "superseded"):
            with self.subTest(status=status):
                p = self.paper(status)
                main = p / "main.tex"
                if status == "orphan":
                    main.write_bytes(main.read_bytes().replace(b"Alpha", rb"\chg{C1}{Alpha}{Gamma}"))
                else:
                    apply.apply(p, [edit()])
                    tagged = main.read_bytes()
                    if status == "accepted":
                        decide.decide(p, [choice()], "Author")
                    else:
                        apply.apply(p, [edit(None, "Delta", replaces="C1")])
                    main.write_bytes(tagged)
                self.assertTrue(decide.check(p)["problems"])
                self.refuse(p, decide.decide, [choice("C1", "rejected")], "Author")
                self.refuse(p, apply.apply, [edit(None, "Beta", replaces="C1")])

    def test_a_real_pending_proposal_removed_by_hand_can_still_be_settled_once(self):
        p = self.paper()
        main = p / "main.tex"
        intended = main.read_bytes().replace(b"Alpha", b"Gamma")
        apply.apply(p, [edit()])
        main.write_bytes(intended)
        settled, = decide.decide(p, [choice()], "Author")
        self.assertIsNone(settled["file"])
        self.assertEqual(main.read_bytes(), intended)
        self.assertEqual(decide.check(p), {"pending": [], "problems": []})
        self.refuse(p, decide.decide, [choice()], "Author")

    def test_reject_a_broken_replacement_after_a_failed_upgrade_restores_legacy_bytes(self):
        p = self.paper()
        env = environment(self.root / "profile")

        def compile_paper():
            return subprocess.run(["pdflatex", "-no-shell-escape", "-interaction=nonstopmode", "main.tex"],
                                  cwd=p, env=env, capture_output=True, timeout=60).returncode

        original = (p / "main.tex").read_bytes()
        self.assertEqual(compile_paper(), 0)
        apply.apply(p, [edit(new=r"\undefinedReplacement{Gamma}")])
        style = p / "tracked.sty"
        style.write_bytes(OLD)
        failed = compile_paper()
        self.assertNotEqual(failed, 0)
        self.assertIn(b"Undefined control sequence", (p / "main.log").read_bytes())
        macros.Macros(p).begin(sha256(OLD).hexdigest())
        reject = [choice(decision="rejected")]
        self.refuse(p, decide.decide, reject, "Author")
        failed = compile_paper()
        self.assertNotEqual(failed, 0)
        self.assertIn(b"Undefined control sequence", (p / "main.log").read_bytes())
        with self.assertRaises(UsageError):
            version.finish_upgrade(p, failed)
        self.assertEqual(style.read_bytes(), OLD)
        decide.decide(p, reject, "Author")
        self.assertEqual((p / "main.tex").read_bytes(), original)
        self.assertEqual(style.read_bytes(), OLD)
        self.assertEqual(compile_paper(), 0)
        self.refuse(p, version.version, exit_code=0)
        self.assertEqual([e["event"] for e in record.read_events(p)], ["proposed", "decided"])
        self.assertEqual(record.export(p)[0]["state"], "rejected")


class MergedRecords(Case):
    def test_a_reply_cannot_add_remove_or_change_the_figures_of_a_note(self):
        for i, (first, second) in enumerate(((None, ["A"]), (["A"], None), (["A"], ["B"]),
                                             (["A"], ["A"]), (None, None))):
            with self.subTest(before=first, after=second):
                p = self.paper(str(i))
                build(p)
                note = noted(1)
                del note["event"]
                original = {**note, **({"figures": first} if first is not None else {})}
                again = {**note, **({"figures": second} if second is not None else {})}
                self.assertEqual(page.intake(p, [original], "Author")["written"], ["N1"])
                prior = snapshot(p)
                if first != second:
                    error = self.refuse(p, page.intake, [again], "Author", {"N1": "Reply"})
                    self.assertIn("figures", error)
                    self.assertEqual(record.latest(record.read_events(p))[("heat/N1", "noted")]["reply"], None)
                self.assertEqual(page.intake(p, [original], "Author", {"N1": "Reply"})["written"], ["N1"])
                current = snapshot(p)
                self.assertEqual({k: current[k] for k in prior}, prior)
                self.assertEqual(len(current), len(prior) + 1)
                joined = record.latest(record.read_events(p))[("heat/N1", "noted")]
                self.assertEqual((joined.get("figures"), joined["reply"]), (first, "Reply"))
                self.assertEqual(page.intake(p, [original], "Author", {"N1": "Reply"})["unchanged"], ["N1"])
                self.assertEqual(snapshot(p), current)

    def test_a_corrected_action_governs_the_author_fold_and_retains_both_operations(self):
        action = event(1, "decision", "C1", decision="accepted", note=None)
        ident = action["id"]
        original = {"event": "acted", "page_event": ident, "kind": "decision", "ref": "C1",
                    "at": action["data"]["at"], "data": {"decision": "accepted", "note": None}}
        update = {"decision": "rejected", "note": "Correction"}
        for mode in ("valid", "wrong", "missing"):
            with self.subTest(mode=mode):
                p = self.paper(mode)
                first = record.write_op(p, "drain", "Author", [original], now=at(1))
                before = first.read_bytes()
                fields = {**original, "data": update}
                if mode != "missing":
                    fields["corrects"] = first.stem if mode == "valid" else "unrelated"
                second = record.write_op(p, "fix", "Author", [fields], now=at(2))
                current = snapshot(p)
                events = record.read_events(p)
                self.assertEqual([e["op"] for e in events], [first.stem, second.stem])
                self.assertEqual(first.read_bytes(), before)
                if mode == "valid":
                    expected = {ident: {**action["data"], **update}}
                    self.assertEqual(record.latest(events)[("heat/" + ident, "acted")]["data"], update)
                    self.assertEqual(record.author_events(events), expected)
                    self.assertEqual(page.recorded_choices(events)["C1"]["decision"], "rejected")
                    self.assertEqual(page.drain(p, expected, "Author")["written"], 0)
                    self.refuse(p, page.drain, {ident: action["data"]}, "Author")
                else:
                    for read in (record.latest, record.author_events, page.recorded_choices):
                        with self.assertRaises(UsageError):
                            read(events)
                self.assertEqual(snapshot(p), current)

    def test_overlapping_allocations_report_every_key_and_both_operations_before_joining(self):
        p = self.paper()
        other = self.root / "other"
        shutil.copytree(p, other)
        for folder, value in ((p, "Gamma"), (other, "Delta")):
            apply.apply(folder, [edit(new=value)])
            build(folder, b"%PDF-1.5 " + value.encode())
            record.write_op(folder, "intake", "Author", [noted(1, value)])
        original = (p / "main.tex").read_bytes()
        for f in record.record_dir(other).iterdir():
            target = record.record_dir(p) / f.name
            self.assertFalse(target.exists())
            shutil.copyfile(f, target)
        names = sorted(f.stem for f in record.record_dir(p).glob("*.jsonl"))
        self.assertEqual(len(names), 6)
        before = snapshot(p)
        checked = run_pt("check", "--paper", p)
        self.assertIn(checked.returncode, (1, 2), checked)
        for word in ("C1", "v1", "N1", *names):
            self.assertIn(word, checked.stderr + checked.stdout)
        for command in (("status",), ("version", "--exit-code", "0"), ("seed",)):
            with self.subTest(command=command):
                isolated = self.root / command[0]
                shutil.copytree(p, isolated)
                pristine = snapshot(isolated)
                result = run_pt(command[0], "--paper", isolated, *command[1:])
                self.assertEqual(result.returncode, 2, result)
                self.assertEqual(result.stdout, "")
                for word in ("C1", "v1", "N1", *names):
                    self.assertIn(word, result.stderr)
                self.assertEqual(snapshot(isolated), pristine)
        for fn, args in ((record.export, ()), (page.documents, ()), (apply.apply, ([edit("sentence", "line")],)),
                         (decide.decide, ([choice()], "Author"))):
            with self.subTest(fn=fn.__name__):
                self.refuse(p, fn, *args)
        self.refuse(p, version.version, exit_code=0)
        self.assertEqual((p / "main.tex").read_bytes(), original)
        self.assertEqual(snapshot(p), before)

    def test_identical_words_do_not_make_two_independent_allocations_one(self):
        p = self.paper()
        one = record.write_op(p, "apply", "Author", [proposed(1)], now=at(1))
        two = record.write_op(p, "apply", "Author", [proposed(1)], now=at(2))
        message = self.refuse(p, record.export)
        for token in ("C1", one.stem, two.stem):
            self.assertIn(token, message)

    def test_an_author_action_id_cannot_hide_a_different_payload(self):
        p = self.paper()
        original = event(1, "decision", "C1", decision="accepted", note=None)
        ident = original["id"]
        self.assertEqual(page.drain(p, {ident: original["data"]}, "Author")["written"], 1)
        action, = record.read_events(p)
        fields = {k: action[k] for k in ("event", "page_event", "kind", "ref", "at", "data")}
        record.write_op(p, "drain", "Author", [fields], now=at(1))
        self.assertEqual(record.export(p), [])
        other = {**fields, "data": {**fields["data"], "decision": "rejected"}}
        bad = record.write_op(p, "drain", "Author", [other], now=at(2))
        message = self.refuse(p, record.export)
        self.assertIn(ident, message)
        self.assertIn(bad.stem, message)

    def test_a_correction_must_refer_to_the_proposal_it_corrects(self):
        p = self.paper()
        first = record.write_op(p, "apply", "Author", [proposed(1)], now=at(1))
        other = record.write_op(p, "apply", "Author", [proposed(2)], now=at(2))
        bad = record.write_op(p, "apply", "Author", [proposed(1, corrects=other.stem)], now=at(3))
        message = self.refuse(p, record.export)
        for item in (first.stem, bad.stem, "C1"):
            self.assertIn(item, message)

    def test_replies_republication_decisions_and_explicit_corrections_are_valid(self):
        p = self.paper()
        v = {"event": "version", "version": "v1", "commit": None, "pdf_sha256": "f" * 64, "pages": 1}
        record.write_op(p, "version", "Author", [v], now=at(1))
        record.write_op(p, "intake", "Author", [noted(1)], now=at(2))
        record.write_op(p, "intake", "Author", [dict(noted(1), reply="Done.")], now=at(3))
        for n in (4, 5):
            record.write_op(p, "page", "Author", [{"event": "page", "url": f"https://example.org/{n}",
                                                   "account": "work"}], now=at(n))
        first = record.write_op(p, "apply", "Author", [proposed(1, 1)], now=at(6))
        fixed = record.write_op(p, "fix", "Author", [proposed(1, 1, after="fixed", corrects=first.stem)], now=at(7))
        record.write_op(p, "fix", "Author", [proposed(1, 1, after="last", corrects=fixed.stem)], now=at(8))
        record.write_op(p, "decide", "Author", [decided(1, text="last")], now=at(9))
        rows = record.export(p)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["proposed"]["after_plain"], rows[0]["state"]), ("last", "accepted"))
        last = record.latest(record.read_events(p))
        self.assertEqual(last["heat/N1", "noted"]["reply"], "Done.")
        self.assertEqual(last["heat/page", "page"]["url"], "https://example.org/5")


class AuthorChoice(Case):
    def test_a_stale_hosted_decision_cannot_override_a_later_choice_or_undo(self):
        for later in ("rejected", None):
            with self.subTest(later=later):
                p = self.paper(str(later))
                src = (p / "main.tex").read_bytes()
                apply.apply(p, [edit(), edit("sentence", "line")])
                build(p)
                first = event(1, "decision", "C1", decision="accepted", note=None)
                actions = {first["id"]: first["data"]}
                page.drain(p, actions, "Author")
                stale, = page.pending(p, actions)["decisions"]
                second = event(2, "decision", "C1", decision=later, note=None)
                actions[second["id"]] = second["data"]
                page.drain(p, actions, "Author")
                decisions = [choice("C2", "rejected"), stale]
                self.refuse(p, decide.decide, decisions, "Author")
                saved = self.root / "decisions.json"
                saved.write_bytes(json.dumps(decisions).encode())
                before = snapshot(p)
                refused = run_pt("--host", "claude", "decide", "--paper", p, "--decisions", saved, "--by", "Author")
                self.assertEqual(refused.returncode, 2, refused)
                self.assertEqual(snapshot(p), before)
                fresh = page.pending(p, actions)["decisions"]
                self.assertEqual([d["decision"] for d in fresh], [later] if later else [])
                current = fresh if later else [choice()]
                decide.decide(p, [choice("C2", "rejected"), *current], "Author")
                self.assertEqual((p / "main.tex").read_bytes(), src if later else src.replace(b"Alpha", b"Gamma"))
                self.assertEqual(record.author_events(record.read_events(p)), actions)
                self.assertEqual(decide.check(p), {"pending": [], "problems": []})

    def test_a_later_author_comment_belongs_to_the_current_decision(self):
        p = self.paper()
        apply.apply(p, [edit()])
        build(p)
        older = event(1, "decision", "C1", decision="accepted", note="First comment")
        newer = event(2, "decision", "C1", decision="accepted", note="Revised comment")
        actions = {a["id"]: a["data"] for a in (older, newer)}
        first = {older["id"]: older["data"]}
        page.drain(p, first, "Author")
        stale = page.pending(p, first)["decisions"]
        self.assertEqual(stale[0]["note"], "First comment")
        page.drain(p, actions, "Author")
        self.refuse(p, decide.decide, stale, "Author")
        self.assertEqual(page.pending(p, first)["decisions"], page.pending(p, actions)["decisions"])
        decide.decide(p, page.pending(p, actions)["decisions"], "Author")
        self.assertEqual(record.export(p)[0]["decided"]["note"], "Revised comment")

    def test_a_replacement_cannot_discard_the_choice_in_the_author_log(self):
        for host in ("claude", "codex"):
            for form in ("replaces", "enclosing"):
                with self.subTest(host=host, form=form):
                    p = self.paper(host + form, host)
                    main = p / "main.tex"
                    original = main.read_bytes()
                    apply.apply(p, [edit()])
                    self.assertEqual(build(p)["version"], "v1")
                    desk = local.PaperDesk(p) if host == "codex" else None
                    accept = event(1, "decision", "C1", decision="accepted", note=None)
                    note = event(2, "note", text="Revise Gamma once more", quote="Gamma", target="text",
                                 version="v1", page=1, rects=[dict(p=1, x=0.1, y=0.1, w=0.2, h=0.02)],
                                 context_before="", context_after=TAIL[:20], reply=None)
                    actions = {e["id"]: e["data"] for e in (accept, note)}
                    if desk:
                        for item in (accept, note):
                            self.assertEqual(desk.act(item)["written"], 1)
                    else:
                        self.assertEqual(page.drain(p, actions, "Author")["written"], 2)
                    work = p / ".papertracked/work"
                    work.mkdir(exist_ok=True)
                    notes, decisions = work / "notes.json", work / "decisions.json"
                    args = ["inbox"] if desk else ["fold", "--events", work / "actions.jsonl"]
                    if not desk:
                        (work / "actions.jsonl").write_text("".join(json.dumps(e) + "\n" for e in (accept, note)),
                                                           encoding="utf-8")
                    result = run_pt("--require-api", "2", "--host", host, *args, "--paper", p,
                                    "--notes", notes, "--decisions", decisions)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    received = json.loads(notes.read_text(encoding="utf-8"))
                    self.assertEqual([n["note"] for n in received], ["N1"])
                    actual = json.loads(decisions.read_text(encoding="utf-8"))
                    self.assertEqual([(d["change"], d["decision"]) for d in actual], [("C1", "accepted")])
                    replacement = (edit(None, "Delta", replaces="C1") if form == "replaces" else
                                   edit(r"\chg{C1}{Alpha}{Gamma} 012", "Delta 012"))
                    self.assertIn("C1", self.refuse(p, apply.apply, [edit("sentence", "line"), replacement]))
                    self.assertEqual(page.pending(p, actions)["decisions"], actual)
                    self.assertEqual(record.author_events(record.read_events(p)), actions)
                    done = run_pt("--require-api", "2", "--host", host, "decide", "--paper", p,
                                  "--decisions", decisions, "--by", "Author")
                    self.assertEqual(done.returncode, 0, done.stderr)
                    page.intake(p, received, "Author")
                    apply.apply(p, [edit("Gamma", "Delta", note="N1")])
                    decide.decide(p, [choice("C2", "rejected")], "Author")
                    self.assertEqual(main.read_bytes(), original.replace(b"Alpha", b"Gamma"))
                    self.assertEqual([r["state"] for r in record.export(p)], ["accepted", "rejected"])
                    self.assertEqual(record.author_events(record.read_events(p)), actions)
                    self.assertEqual(page.pending(p, actions)["decisions"], [])

    def test_reversed_choice_releases_only_its_own_change(self):
        p = self.paper()
        apply.apply(p, [edit(), edit("sentence", "line")])
        build(p)
        actions = [event(1, "decision", "C1", decision="accepted", note=None),
                   event(2, "decision", "C2", decision="rejected", note=None),
                   event(3, "decision", "C1", decision=None, note=None)]
        raw = {a["id"]: a["data"] for a in actions}
        self.assertEqual(page.drain(p, raw, "Author")["written"], 3)
        self.refuse(p, apply.apply, [edit(None, "phrase", replaces="C2")])
        changed, = apply.apply(p, [edit(None, "Delta", replaces="C1")])
        self.assertEqual(changed["superseded"], ["C1"])
        self.assertEqual([d["change"] for d in page.pending(p, raw)["decisions"]], ["C2"])
        self.assertEqual(record.author_events(record.read_events(p)), raw)


if __name__ == "__main__":
    unittest.main()
