"""decide removes tags and records the decisions, and check compares record and source."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import EXAMPLE, ORIGINAL, ROUND1, SCRIPTS, paper_copy, without_tags  # noqa: E402
from ptlib import UsageError  # noqa: E402
from ptlib import apply, decide, record, tex  # noqa: E402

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
        self.refused([{"change": "C9", "decision": "accepted", "via": "chat"}], "neither pending")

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
                         ["C1 stands in the source, but the record has no change C1."])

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
            return subprocess.run([sys.executable, str(SCRIPTS / "pt.py"), "check", "--paper", str(self.paper)],
                                  capture_output=True, text=True).returncode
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


if __name__ == "__main__":
    unittest.main()
