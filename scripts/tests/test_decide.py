"""decide removes tags and records the decisions, and check compares record and source."""
import json
import re
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import EXAMPLE, ORIGINAL, ROUND1, paper_copy, run_pt, snapshot, without_tags  # noqa: E402
from papertracked import UsageError, apply, decide, page, record, tex  # noqa: E402

FINALIZE1 = decide.load_decisions(EXAMPLE / "fixtures" / "finalize1.json")
REJECTED = "governs this process\n\\citep{fourier1822}."
ACCEPTED = ORIGINAL.replace("states the law and its", "states the law of heat conduction and its")


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pt-decide-"))
        self.paper = paper_copy(self.tmp / "paper")
        self.main = self.paper / "main.tex"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def source(self) -> str:
        return self.main.read_bytes().decode("utf-8")

    def accept_reject_supersede(self):
        apply.apply(self.paper, ROUND1)
        apply.apply(self.paper, [{"file": "main.tex", "replaces": "C3", "new": " and other shapes", "why": "Shorter."}])
        return decide.decide(self.paper, FINALIZE1, by="Ada")


class AcceptRejectSupersede(Case):
    """Accepting, rejecting and superseding leave the record and the source in agreement, on LF and on CRLF line ends."""

    def run_check(self, newline: str):
        self.main.write_bytes(ORIGINAL.replace("\n", newline).encode("utf-8"))
        self.accept_reject_supersede()
        text = self.source()
        undecided = sorted(r["key"].partition("/")[2] for r in record.export(self.paper) if r["state"] == "undecided")
        in_source = sorted(t.id for t in tex.find_tags(text))
        self.assertEqual(undecided, in_source)
        self.assertEqual(in_source, ["C4"])
        self.assertIn(REJECTED.replace("\n", newline), text)
        self.assertEqual(without_tags(text, "old"), ACCEPTED.replace("\n", newline))
        self.assertEqual(decide.check(self.paper), {"pending": ["C4"], "problems": []})
        states = {r["key"]: r["state"] for r in record.export(self.paper)}
        self.assertEqual(states, {"heat/C1": "rejected", "heat/C2": "accepted",
                                  "heat/C3": "superseded", "heat/C4": "undecided"})

    def test_lf(self):
        self.run_check("\n")

    def test_crlf(self):
        self.run_check("\r\n")

    def test_the_decided_events_carry_the_way_and_the_words(self):
        self.accept_reject_supersede()
        rows = {r["key"]: r["decided"] for r in record.export(self.paper)}
        self.assertEqual((rows["heat/C1"]["via"], rows["heat/C1"]["note"], rows["heat/C1"]["by"]),
                         ("chat", "keep the citation as it was", "Ada"))
        self.assertEqual(rows["heat/C2"]["text_as_decided_plain"], "of heat conduction")
        self.assertEqual(rows["heat/C1"]["text_as_decided_plain"], "this process [fourier1822]")


class Refusals(Case):
    def refused(self, decisions, message, by="Ada"):
        apply.apply(self.paper, ROUND1)
        before, files = self.source(), sorted(os.listdir(record.record_dir(self.paper)))
        with self.assertRaisesRegex(UsageError, message):
            decide.decide(self.paper, decisions, by=by)
        self.assertEqual(self.source(), before)
        self.assertEqual(sorted(os.listdir(record.record_dir(self.paper))), files)

    def test_a_change_that_is_not_pending(self):
        self.refused([{"change": "C9", "decision": "accepted", "via": "chat"}],
                     "C9.*neither pending.*undecided proposal")

    def test_a_change_decided_twice(self):
        self.refused([{"change": "C1", "decision": "accepted", "via": "chat"},
                      {"change": "C1", "decision": "rejected", "via": "chat"}], "second time")

    def test_a_decision_that_is_not_accept_or_reject(self):
        self.refused([{"change": "C1", "decision": "superseded", "via": "chat"}], "accepted or rejected")

    def test_a_way_that_is_not_known(self):
        self.refused([{"change": "C1", "decision": "accepted", "via": "email"}], "finalize, note or chat")

    def test_a_decision_without_the_author(self):
        self.refused([{"change": "C1", "decision": "accepted", "via": "chat"}], "author's name", by=" ")


class Check(Case):
    def test_a_tag_written_by_hand(self):
        self.main.write_text(ORIGINAL.replace("A thin rod", "\\chg{C1}{A}{The} thin rod"), encoding="utf-8")
        self.assertEqual(decide.check(self.paper)["problems"],
                         ["C1 stands in the source, but the record has no change C1. "
                          "Put the text you want by hand in place of the tag, and keep every word after it."])

    def test_a_tag_removed_by_hand_and_its_decision_recorded_afterwards(self):
        apply.apply(self.paper, ROUND1[:1])
        self.main.write_text(without_tags(self.source(), "new"), encoding="utf-8")
        self.assertIn("its tag is gone", decide.check(self.paper)["problems"][0])
        results = decide.decide(self.paper, [{"change": "C1", "decision": "accepted", "via": "chat",
                                              "note": "I accepted it by hand"}], by="Ada")
        self.assertIsNone(results[0]["file"])
        self.assertEqual(decide.check(self.paper), {"pending": [], "problems": []})

    def test_a_decided_change_whose_tag_still_stands(self):
        apply.apply(self.paper, ROUND1[:1])
        record.write_op(self.paper, "decide", "Ada", [{
            "event": "decided", "change": "C1", "decision": "accepted", "via": "chat", "note": None,
            "commit": None, "text_as_decided_plain": None, "replaced_by": None}])
        self.assertIn("still stands", decide.check(self.paper)["problems"][0])

    def test_a_commented_tag_is_not_pending(self):
        apply.apply(self.paper, ROUND1[:1])
        self.main.write_text(self.source().replace("governs \\chg{C1}", "governs\n% \\chg{C1}"), encoding="utf-8")
        self.assertEqual(decide.check(self.paper)["pending"], [])

    def test_the_command_line_exit_code_says_whether_problems_were_found(self):
        def check():
            return run_pt("check", "--paper", str(self.paper)).returncode
        apply.apply(self.paper, ROUND1[:1])
        self.assertEqual(check(), 0)
        self.main.write_text(ORIGINAL, encoding="utf-8")
        self.assertEqual(check(), 1)


class Consolidate(Case):
    def test_copies_only_what_is_missing_and_changes_nothing(self):
        home = self.tmp / "home"
        apply.apply(self.paper, ROUND1)
        self.assertEqual(record.consolidate(self.paper, home)["copied"], 1)
        decide.decide(self.paper, FINALIZE1, by="Ada")
        result = record.consolidate(self.paper, home)
        self.assertEqual((result["copied"], result["present"]), (1, 1))
        names = sorted(os.listdir(home / "record" / "heat"))
        self.assertEqual(names, sorted(os.listdir(record.record_dir(self.paper))))

    def test_a_file_with_other_content_stops_the_copy(self):
        home = self.tmp / "home"
        path = record.write_op(self.paper, "apply", "agent", [ROUND1_EVENT])
        (home / "record" / "heat").mkdir(parents=True)
        (home / "record" / "heat" / path.name).write_text("other\n", encoding="utf-8")
        with self.assertRaisesRegex(UsageError, "other content"):
            record.consolidate(self.paper, home)


ROUND1_EVENT = {"event": "excluded", "change": "C1", "exclude": True, "why": "a test"}


class StandingChanges(Case):
    """Existing papers may have proposals that a newer apply would refuse."""

    def standing(self, paper, parts, nl="\n"):
        # Write the original proposal operation directly. A tuple marks an
        # (old, new) passage. Every batch starts in a different source file.
        events = []
        for name, pieces in (("main.tex", [("First", "Earlier"), " file.\n\\input{part}\n"]),
                             ("part.tex", parts)):
            text = ""
            for piece in pieces:
                if isinstance(piece, str):
                    text += piece
                    continue
                old, new = piece
                change = f"C{len(events) + 1}"
                tag = f"\\chg{{{change}}}{{{old}}}{{{new}}}"
                events.append({"event": "proposed", "change": change, "note": None, "target": "text",
                               "on": "original", "origin": "agent", "file": name, "line": text.count("\n") + 1,
                               "commit": None, "before_tex": old, "before_plain": tex.plain(old),
                               "after_tex": tag, "after_plain": tex.plain(new), "context_before": tex.plain(text),
                               "context_after": "", "context_flags": [], "why": "Revise."})
                text += tag
            (paper / name).write_bytes(text.replace("\n", nl).encode())
        record.write_op(paper, "apply", "agent", events)
        ids = [event["change"] for event in events]
        self.assertEqual([row["state"] for row in record.export(paper)], ["undecided"] * len(ids))
        return [{"change": change, "decision": "accepted", "via": "chat"} for change in ids]

    def refuse(self, paper, choices, affected, advice):
        before = snapshot(paper)
        with self.assertRaises(UsageError) as caught:
            decide.decide(paper, choices, "Ada")
        self.assertEqual(snapshot(paper), before)
        message = str(caught.exception)
        self.assertRegex(message, affected)
        report = decide.check(paper)
        self.assertRegex("\n".join(report["problems"]), affected)
        self.assertRegex("\n".join(report["problems"]), advice)
        self.assertEqual(snapshot(paper), before)
        self.assertRegex(message, r"(?i)supersed|replaces")
        self.assertRegex(message, advice)

    cases = [
        ("$p", "=", r"\le", "q$"),
        (r"$p\le", "+", "x", "q$"),
        (r"$p\le", "+", "", "q$"),
        ("Words ", "and so on", r"\ldots", " here."),
        (r"Words \ldots", ",", "", " here."),
        ("Use ", "this", r"\foo", "  [note]"),
        ("Use ", "this", r"\foo", "*"),
        (r"Use \foo", "!", "", " [note]"),
        (r"Use \foo", "!", "*", "."),
        ("First\n", "Delete", "", "\nLast"),
        ("First\n\t", "Delete", "", "  \nLast"),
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

    def test_check_and_accept_explain_both_readings_of_a_bracket(self):
        for i, (parts, command, side) in enumerate([
            ([r"See \cite", ("", "[p.~3]"), "{a}."], r"\cite", "start"),
            (["Use ", ("this", r"\foo"), "[note]"], r"\foo", "end"),
        ]):
            with self.subTest(command=command):
                paper = paper_copy(self.tmp / f"bracket-{i}")
                choices = self.standing(paper, parts)
                advice = (f"Accept would let {command} read the [ after it. If it should, take {command} and "
                          f"everything it reads into both texts. If not, {side} the new text with {{}}.")
                self.refuse(paper, choices, r"\bC2\b", re.escape(advice))

    def test_unsafe_accept_names_the_change_to_supersede_and_preserves_both_files_and_record(self):
        for nl in ("\n", "\r\n"):
            for i, (left, old, new, right) in enumerate(self.cases):
                with self.subTest(nl=nl, left=left, old=old, new=new, right=right):
                    paper = paper_copy(self.tmp / f"accept-{len(nl)}-{i}")
                    choices = self.standing(paper, [left, (old, new), right, "\n"], nl)
                    self.refuse(paper, choices, r"\bC2\b", r"(?i)line break|newline|end of (?:the )?line"
                                if old == "Delete" else r"\{\}|(?i:brace|group|widen|include)")

    def test_reject_restores_the_exact_original_bytes_for_every_unsafe_accept(self):
        for nl in ("\n", "\r\n"):
            for i, (left, old, new, right) in enumerate(self.cases):
                with self.subTest(nl=nl, left=left, old=old, new=new, right=right):
                    paper = paper_copy(self.tmp / f"reject-{len(nl)}-{i}")
                    choices = self.standing(paper, [left, (old, new), right, "\n"], nl)
                    decide.decide(paper, [{**c, "decision": "rejected"} for c in choices], "Ada")
                    self.assertEqual((paper / "main.tex").read_bytes(),
                                     "First file.\n\\input{part}\n".replace("\n", nl).encode())
                    self.assertEqual((paper / "part.tex").read_bytes(), (left + old + right + "\n").replace("\n", nl).encode())
                    self.assertEqual(decide.check(paper), {"pending": [], "problems": []})
                    self.assertEqual([r["state"] for r in record.export(paper)], ["rejected", "rejected"])

    def test_accept_checks_the_final_join_of_adjacent_choices_in_both_orders(self):
        for i, parts in enumerate([
            ["$p", ("=", r"\le"), ("+", "q"), "z$"],
            ["Words ", ("yet", r"\ldots"), ("!", " "), "here"],
            ["Use ", ("this", r"\foo"), ("!", "[x]"), "now"],
            ["First\n", ("A", ""), ("B", ""), "\nLast"],
        ]):
            for reverse in (False, True):
                with self.subTest(parts=parts, reverse=reverse):
                    paper = paper_copy(self.tmp / f"batch-{i}-{reverse}")
                    choices = self.standing(paper, parts)
                    if reverse:
                        choices[1:] = reversed(choices[1:])
                    self.refuse(paper, choices, r"\bC[23]\b", r"(?i)line break|newline|end of (?:the )?line"
                                if "\n" in parts[0] else r"\{\}|(?i:brace|group|widen|include)")

    def test_rejecting_a_neighbor_can_expose_a_hazard_that_accepting_it_avoids(self):
        choices = self.standing(self.paper, ["$p", ("=", r"\le"), ("q", "+"), "z$"])
        self.refuse(self.paper, [*choices[:2], {**choices[2], "decision": "rejected"}],
                    r"\bC2\b", r"\{\}|(?i:brace|group|widen|include)")

    def test_a_joint_accept_cannot_depend_on_the_neighbor_being_accepted(self):
        choices = self.standing(self.paper, ["$p", ("=", r"\le"), ("q", "+"), "z$"])
        self.refuse(self.paper, choices, r"\bC2\b", r"\{\}|(?i:group)")

    def test_every_unsafe_change_is_named_before_a_decision_and_an_unrelated_edit_can_proceed(self):
        choices = self.standing(self.paper, ["$p ", ("=", r"\le"), " q$ and ", ("this", r"\ldots"),
                                             " here. ", ("slow", "fast"), "."])
        report = decide.check(self.paper)
        self.assertEqual(report["pending"], ["C1", "C2", "C3", "C4"])
        self.assertEqual(set(re.findall(r"\bC\d+\b", "\n".join(report["problems"]))), {"C2", "C3"})
        for index in (1, 2):
            self.refuse(self.paper, [choices[index]], choices[index]["change"], r"\{\}|(?i:group)")
        apply.apply(self.paper, [{"file": "part.tex", "old": "and", "new": "or", "why": "Alternate."}])
        decide.decide(self.paper, [choices[0], choices[3]], "Ada")
        self.assertIn(b"fast.", (self.paper / "part.tex").read_bytes())
        report = decide.check(self.paper)
        self.assertEqual(report["pending"], ["C2", "C3", "C5"])
        self.assertEqual(set(re.findall(r"\bC\d+\b", "\n".join(report["problems"]))), {"C2", "C3"})

    def test_the_neighbor_can_be_standing_accepted_or_rejected(self):
        for state in ("standing", "accepted", "rejected"):
            for old, new in (("q", "+"), ("+", "q")):
                with self.subTest(state=state, old=old):
                    paper = paper_copy(self.tmp / f"{state}-{old}")
                    choices = self.standing(paper, ["$p", ("=", r"\le"), (old, new), "z$"])
                    if state != "standing":
                        neighbor = {**choices[2], "decision": state}
                        if state == "accepted" and new == "q":
                            self.refuse(paper, [neighbor], r"\bC3\b", r"\{\}|(?i:group)")
                            continue
                        decide.decide(paper, [neighbor], "Ada")
                    if state == "standing" or (old if state == "rejected" else new) == "q":
                        self.refuse(paper, [choices[1]], r"\bC2\b", r"\{\}|(?i:group)")
                    else:
                        self.assertEqual(decide.check(paper), {"pending": ["C1", "C2"], "problems": []})
                        decide.decide(paper, [choices[1]], "Ada")
                        self.assertEqual((paper / "part.tex").read_bytes(), b"$p\\le+z$")

    def test_already_damaged_footnote_cannot_be_decided_until_the_original_is_restored(self):
        for nl in ("\n", "\r\n"):
            for tail in (" word\n and more} tail.", " word."):
                with self.subTest(nl=nl, tail=tail):
                    paper = paper_copy(self.tmp / f"damaged-{len(nl)}-{len(tail)}")
                    left = r"A\footnote{one " if "}" in tail else "A "
                    choices = self.standing(paper, [left, ("bad", "good % check"), tail], nl)
                    before = snapshot(paper)
                    with self.subTest(step="check"):
                        problems = "\n".join(decide.check(paper)["problems"])
                        self.assertRegex(problems, r"\bC2\b")
                        self.assertRegex(problems, r"(?i)restore|by hand|manual")
                        self.assertEqual(snapshot(paper), before)
                    for decision in ("accepted", "rejected"):
                        with self.subTest(decision=decision):
                            copy = shutil.copytree(paper, paper.with_name(paper.name + decision))
                            initial = snapshot(copy)
                            with self.assertRaisesRegex(UsageError, r"\bC2\b"):
                                decide.decide(copy, [choices[0], {**choices[1], "decision": decision}], "Ada")
                            self.assertEqual(snapshot(copy), initial)
                    restored = (left + "bad" + tail).replace("\n", nl).encode()
                    (paper / "part.tex").write_bytes(restored)
                    decide.decide(paper, [{**choices[1], "decision": "rejected"}], "Ada")
                    self.assertEqual((paper / "part.tex").read_bytes(), restored)
                    self.assertEqual(decide.check(paper), {"pending": ["C1"], "problems": []})
                    self.assertEqual(record.export(paper)[1]["state"], "rejected")

    def test_the_author_decides_the_replacement_of_an_unsafe_accept_once(self):
        self.standing(self.paper, ["$p", ("=", r"\le"), "q$"])
        events = {}
        words = "Please retain this inequality."

        def on_desk(change, note):
            n = len(events) + 1
            at = f"2026-12-20T10:00:{n:02d}.000Z"
            ident = f"E20261220T1000{n:02d}000Z{n:06x}"
            events[ident] = {"kind": "decision", "ref": change, "at": at, "decision": "accepted", "note": note}
            self.assertEqual(page.drain(self.paper, events, "Ada")["written"], 1)
            return page.pending(self.paper, events)["decisions"]

        accepted = on_desk("C2", words)
        self.assertEqual([c["change"] for c in accepted], ["C2"])
        before = snapshot(self.paper)
        report = "\n".join(decide.check(self.paper)["problems"])
        with self.assertRaises(UsageError) as caught:
            decide.decide(self.paper, accepted, "Ada")
        self.assertEqual(snapshot(self.paper), before)
        for advice in (report, str(caught.exception)):
            self.assertIn("C2", advice)
            self.assertIn("{}", advice)
            self.assertIn("replaces", advice)
            self.assertIn("author decides the new change", advice)
            self.assertNotRegex(advice, r"(?i)withdraw|clear")
        edit = {"file": "part.tex", "replaces": "C2", "new": r"\le{}", "why": "Keep the operand."}
        apply.apply(self.paper, [edit])
        self.assertEqual(page.pending(self.paper, events)["decisions"], [])
        self.assertEqual(decide.check(self.paper), {"pending": ["C1", "C3"], "problems": []})
        action, = [e for e in record.read_events(self.paper) if e["event"] == "acted"]
        self.assertEqual((action["ref"], action["data"]["decision"], action["data"]["note"]),
                         ("C2", "accepted", words))
        decision = record.export(self.paper)[1]["decided"]
        self.assertEqual(decision["replaced_by"], "C3")
        self.assertEqual(decision["note"], words)
        fresh = on_desk("C3", None)
        self.assertEqual([c["change"] for c in fresh], ["C3"])
        decide.decide(self.paper, fresh, "Ada")
        self.assertEqual(page.pending(self.paper, events)["decisions"], [])
        self.assertEqual((self.paper / "part.tex").read_bytes(), b"$p\\le{}q$")
        self.assertEqual([row["state"] for row in record.export(self.paper)],
                         ["undecided", "superseded", "accepted"])

    def test_a_hidden_command_naming_the_change_is_not_hand_removal(self):
        for i, fragment in enumerate((r"\\chg{C1}", r"\\\\chg{C1}{First}", r"\\chg  {C1}{First}{Edited}",
                                      "\\\\chg\n{C1", r"% copy \\chg{C1}{First}{Earlier}")):
            for nl in ("\n", "\r\n"):
                with self.subTest(fragment=fragment, nl=nl):
                    p = paper_copy(self.tmp / f"moved-{i}-{len(nl)}")
                    choices = self.standing(p, [("Other", "Next")], nl)
                    (p / "main.tex").write_bytes(b"First file." + nl.encode())
                    other = p / "moved.tex"
                    other.write_bytes(("Heading\n" + fragment + "\nKeep this.").replace("\n", nl).encode())
                    before = snapshot(p)
                    report = "\n".join(decide.check(p)["problems"])
                    for state in ("accepted", "rejected"):
                        with self.assertRaises(UsageError) as caught:
                            decide.decide(p, [choices[1], {**choices[0], "decision": state}], "Ada")
                        self.assertEqual(snapshot(p), before)
                        for message in (report, str(caught.exception)):
                            self.assertIn("C1", message)
                            self.assertIn("moved.tex at line 2", message)
                            self.assertIn("delete the copy", message)
                    other.write_bytes(b"Heading\nKeep this.")
                    decide.decide(p, [{**choices[0], "decision": "rejected"}], "Ada")
                    self.assertEqual(decide.check(p), {"pending": ["C2"], "problems": []})

    def test_a_quotation_or_escaped_command_identifies_the_physical_file_and_line(self):
        for i, nl in enumerate(("\r", "\n", "\r\n")):
            for kind in ("comment", "escaped"):
                with self.subTest(nl=nl, kind=kind):
                    p = paper_copy(self.tmp / f"line-{i}-{kind}")
                    choices = self.standing(p, [("Other", "Next")])
                    (p / "main.tex").write_bytes(b"First file.\n")
                    quoted = r"% copy \chg{C1}{First}{Earlier}" if kind == "comment" else r"\\chg{C1}{Edited}"
                    where = p / "moved.tex"
                    where.write_bytes(("Heading" + nl + quoted).encode())
                    before = snapshot(p)
                    report = "\n".join(decide.check(p)["problems"])
                    self.assertEqual(snapshot(p), before)
                    for state in ("accepted", "rejected"):
                        with self.subTest(state=state):
                            with self.assertRaises(UsageError) as caught:
                                decide.decide(p, [choices[1], {**choices[0], "decision": state}], "Ada")
                            self.assertEqual(snapshot(p), before)
                            for message in (report, str(caught.exception)):
                                self.assertIn("C1", message)
                                self.assertRegex(message, r"moved\.tex at line 2\b")
                                self.assertIn("delete the copy", message)
                                self.assertIn(r"recorded \chg command only", message)
                                self.assertIn("keep every word after it", message)

    def test_a_comment_ends_before_a_live_tag_on_the_next_physical_line(self):
        for i, nl in enumerate(("\r", "\n", "\r\n")):
            for state, word in (("accepted", "idea"), ("rejected", "word")):
                with self.subTest(nl=nl, decision=state):
                    p = paper_copy(self.tmp / f"live-{i}-{state}")
                    prefix = "Heading.% previous" + nl
                    choices = self.standing(p, [prefix, ("word", "idea"), " after.\n"])
                    before = snapshot(p)
                    report = decide.check(p)
                    self.assertEqual(snapshot(p), before)
                    self.assertEqual(report, {"pending": ["C1", "C2"], "problems": []})
                    result = decide.decide(p, [{**choices[1], "decision": state}], "Ada")
                    self.assertEqual(result[0]["file"], "part.tex")
                    self.assertEqual((p / "part.tex").read_bytes(), (prefix + word + " after.\n").encode())
                    self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})

    def test_an_escaped_reference_to_c10_does_not_block_hand_removal_of_c1(self):
        choices = self.standing(self.paper, [("Other", "Next")])
        self.main.write_bytes(b"Earlier file.\n% \\\\chg{C10}{First}{Earlier}\n")
        initial = self.main.read_bytes()
        result = decide.decide(self.paper, choices[:1], "Ada")
        self.assertIsNone(result[0]["file"])
        self.assertEqual(self.main.read_bytes(), initial)
        self.assertEqual(decide.check(self.paper), {"pending": ["C2"], "problems": []})

    def test_the_space_after_a_backslash_in_a_legacy_proposal(self):
        choices = self.standing(self.paper, ["a\\", (" ", ""), "\\ b\n"])
        source = self.paper / "part.tex"
        self.assertEqual(source.read_bytes(), b"a\\\\chg{C2}{ }{}\\ b\n")
        before = snapshot(self.paper)
        report = "\n".join(decide.check(self.paper)["problems"])
        for state in ("accepted", "rejected"):
            with self.assertRaises(UsageError) as caught:
                decide.decide(self.paper, [choices[0], {**choices[1], "decision": state}], "Ada")
            self.assertEqual(snapshot(self.paper), before)
            for message in (report, str(caught.exception)):
                self.assertIn("C2", message)
                self.assertIn("part.tex at line 1", message)
                self.assertIn(r"recorded \chg command only", message)
                self.assertIn("keep every word after it", message)
                self.assertIn("record the rejection", message)
        source.write_bytes(b"a\\ \\ b\n")
        decide.decide(self.paper, [{**choices[1], "decision": "rejected"}], "Ada")
        self.assertEqual(source.read_bytes(), b"a\\ \\ b\n")
        self.assertEqual(decide.check(self.paper), {"pending": ["C1"], "problems": []})

    def test_the_authors_wording_needs_a_new_proposal(self):
        choices = self.standing(self.paper, [("slow", "quick"), " reply."])
        source = self.paper / "part.tex"
        saved = source.read_bytes()
        for side in (b"slow", b"quick"):
            source.write_bytes(saved.replace(side, b"prompt"))
            before = snapshot(self.paper)
            report = "\n".join(decide.check(self.paper)["problems"])
            for state in ("accepted", "rejected"):
                with self.assertRaises(UsageError) as caught:
                    decide.decide(self.paper, [choices[0], {**choices[1], "decision": state}], "Ada")
                self.assertEqual(snapshot(self.paper), before)
                for message in (report, str(caught.exception)):
                    self.assertIn("C2", message)
                    self.assertIn("restore the recorded tag", message)
                    self.assertIn("wording as a new change", message)
        source.write_bytes(saved)
        apply.apply(self.paper, [{"file": "part.tex", "replaces": "C2", "new": "prompt", "why": "Author's wording."}])
        self.assertEqual(source.read_bytes(), b"\\chg{C3}{slow}{prompt} reply.")
        decide.decide(self.paper, [{**choices[1], "change": "C3"}], "Ada")
        self.assertEqual(source.read_bytes(), b"prompt reply.")

    def test_a_damaged_tag_returning_after_a_decision_cannot_swallow_other_words(self):
        source = self.paper / "part.tex"
        tail = " word\n and more} tail."
        choices = self.standing(self.paper, [r"A\footnote{one ", ("bad", "good % check"), tail])
        damaged = source.read_bytes()
        restored = (r"A\footnote{one bad" + tail).encode()
        source.write_bytes(restored)
        decide.decide(self.paper, [{**choices[1], "decision": "rejected"}], "Ada")
        source.write_bytes(damaged)
        before = snapshot(self.paper)
        report = "\n".join(decide.check(self.paper)["problems"])
        for state in ("accepted", "rejected"):
            with self.assertRaisesRegex(UsageError, "undecided proposal. Refresh the inbox or page"):
                decide.decide(self.paper, [choices[0], {**choices[1], "decision": state}], "Ada")
            self.assertEqual(snapshot(self.paper), before)
        self.assertIn("C2 is rejected", report)
        self.assertIn("tag still stands", report)
        source.write_bytes(restored)
        self.assertEqual(decide.check(self.paper), {"pending": ["C1"], "problems": []})

    def test_opposite_choices_on_touching_tags_from_a_windows_paper(self):
        # In 0.1.3 the first old side captured CR and the second started with LF.
        for nl in ("\n", "\r\n"):
            for left in ("accepted", "rejected"):
                for reverse in (False, True):
                    with self.subTest(nl=nl, left=left, reverse=reverse):
                        p = paper_copy(self.tmp / f"touch-{len(nl)}-{left}-{reverse}")
                        cr = nl[:-1]
                        parts = ["First ", ("red" + cr, "gold"), ("\nBlue", "green"), " tail." + nl]
                        _, a, b = self.standing(p, parts)
                        if left == "rejected":
                            a["decision"] = "rejected"
                            final = "red" + cr + "green"
                        else:
                            b["decision"] = "rejected"
                            final = "gold\nBlue"
                        decide.decide(p, [b, a] if reverse else [a, b], "Ada")
                        self.assertEqual((p / "part.tex").read_bytes(), ("First " + final + " tail." + nl).encode())
                        self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})

    def test_a_standing_choice_is_judged_before_any_edit_in_the_batch(self):
        # Changing the following operand can join or separate the command name.
        for i, (following, replacement, choice, allowed) in enumerate((
                ("q", "+", "accepted", True), ("+", "q", "accepted", False),
                ("q", "+", "rejected", False), ("+", "q", "rejected", False))):
            with self.subTest(following=following, choice=choice):
                p = paper_copy(self.tmp / f"desk-{i}")
                self.standing(p, ["$p", ("=", r"\le"), following + "z$"])
                events = {"E20261220T100001000Z000001": {
                    "kind": "decision", "ref": "C2", "at": "2026-12-20T10:00:01.000Z",
                    "decision": choice, "note": "Preserve my choice."}}
                page.drain(p, events, "Ada")
                edits = [{"file": "part.tex", "old": following, "new": replacement, "why": "Change the operand."},
                         {"file": "part.tex", "replaces": "C2", "new": r"\le{}", "why": "Protect the operand."}]
                if allowed:
                    apply.apply(p, edits)
                    self.assertEqual(decide.check(p), {"pending": ["C1", "C3", "C4"], "problems": []})
                    self.assertEqual(record.export(p)[1]["decided"]["note"], "Preserve my choice.")
                else:
                    before = snapshot(p)
                    with self.assertRaisesRegex(UsageError, r"C2.*[Aa]pply that decision first"):
                        apply.apply(p, edits)
                    self.assertEqual(snapshot(p), before)
                    decide.decide(p, page.pending(p, events)["decisions"], "Ada")
                    expected = r"\le" if choice == "accepted" else "="
                    self.assertEqual((p / "part.tex").read_bytes(), ("$p" + expected + following + "z$").encode())

    def test_a_single_unsafe_accept_leaves_the_other_pending_change_alone(self):
        choices = self.standing(self.paper, ["$p", ("=", r"\le"), "q$"])
        self.refuse(self.paper, [choices[1]], r"\bC2\b", r"\{\}|(?i:brace|group|widen|include)")

    def test_a_safe_supersession_can_be_accepted(self):
        self.standing(self.paper, ["$p", ("=", r"\le"), "q$"])
        apply.apply(self.paper, [{"file": "part.tex", "replaces": "C2", "new": r"\le{}", "why": "Keep q."}])
        decide.decide(self.paper, [{"change": "C3", "decision": "accepted", "via": "chat"}], "Ada")
        self.assertEqual((self.paper / "part.tex").read_bytes(), b"$p\\le{}q$")
        self.assertEqual(decide.check(self.paper), {"pending": ["C1"], "problems": []})

    def test_deleting_punctuation_can_extend_a_command_separator_over_a_printed_space(self):
        # TeX already skips the gap before the comma. Only the space
        # following it prints, and that space must survive the edit.
        gaps = [" ", "  \t ", "\n", "\t\n  ", "% note\n", " % first\n  % second\n\t"]
        for nl in ("\n", "\r\n"):
            for i, gap in enumerate(gaps):
                with self.subTest(nl=nl, gap=gap):
                    paper = paper_copy(self.tmp / f"gap-{len(nl)}-{i}")
                    left = "Use \\TeX" + gap
                    choices = self.standing(paper, [left, (",", ""), " here.\n"], nl)
                    self.refuse(paper, choices, r"\bC2\b", r"\{\}|(?i:brace|group|widen|include)")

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
                choices = self.standing(paper, [left, (old, ""), right])
                decide.decide(paper, choices, "Ada")
                self.assertEqual((paper / "part.tex").read_bytes(), (left + right).encode())
                self.assertEqual(decide.check(paper), {"pending": [], "problems": []})


if __name__ == "__main__":
    unittest.main()
