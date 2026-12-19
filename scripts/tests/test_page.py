"""The page as a view of the record: intake of notes and seed of a page."""
import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import EXAMPLE, ROUND1, SCRIPTS, paper_copy  # noqa: E402
from ptlib import UsageError, apply, decide, page, record  # noqa: E402

NOTES = json.loads((EXAMPLE / "fixtures" / "notes1.json").read_text(encoding="utf-8"))
FINALIZE = json.loads((EXAMPLE / "fixtures" / "finalize1.json").read_text(encoding="utf-8"))


class PageDatabase:
    """The page database as db_write treats it: a write to a document that exists names its version."""

    def __init__(self):
        self.docs = {}

    def write(self, batch):
        for op in batch:
            path, known = op["path"], self.docs.get(op["path"])
            if known is not None and op.get("ifVersion") != known[1]:
                raise AssertionError(f"{op['op']} on {path} without its present version")
            if op["op"] == "delete":
                self.docs.pop(path, None)
            elif op["op"] == "set":
                self.docs[path] = (copy.deepcopy(op["data"]), 1)
            else:
                self.docs[path] = ({**known[0], **copy.deepcopy(op["data"])}, known[1] + 1)

    def listing(self):
        """The page file that db_list of each collection gives."""
        out = {}
        for path, (data, version) in sorted(self.docs.items()):
            collection, _, ident = path.partition("/")
            out.setdefault(collection, []).append({"id": ident, "data": data, "version": version})
        return out

    def count(self, collection):
        return sum(1 for path in self.docs if path.startswith(collection + "/"))


def first_version(paper):
    record.write_op(paper, "version", "agent", [{"key": "heat/v1", "event": "version", "version": "v1",
                                                  "commit": None, "pdf_sha256": "0" * 64, "pages": 1}])


class Intake(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pt-page-"))
        self.paper = paper_copy(self.tmp / "paper")
        first_version(self.paper)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def noted(self):
        return {key: event for (key, kind), event in record.latest(record.read_events(self.paper)).items()
                if kind == "noted"}

    def test_a_page_note_arrives_as_a_noted_event(self):
        self.assertEqual(page.intake(self.paper, NOTES, "A. Author"), {"written": ["N1", "N2"], "unchanged": []})
        event = self.noted()["heat/N1"]
        expected = {f: v for f, v in NOTES[0].items() if f != "created"}
        self.assertEqual({f: event[f] for f in expected}, expected)
        self.assertEqual((event["op"].split("-")[0], event["by"]), ("intake", "A. Author"))

    def test_intake_writes_only_what_the_record_lacks(self):
        page.intake(self.paper, NOTES, "A. Author")
        self.assertEqual(page.intake(self.paper, NOTES, "A. Author"), {"written": [], "unchanged": ["N1", "N2"]})
        self.assertEqual(len(list((self.paper / ".papertracked" / "record").glob("intake-*.jsonl"))), 1)

    def test_a_reply_is_written_once(self):
        page.intake(self.paper, NOTES, "A. Author")
        replied = copy.deepcopy(NOTES)
        replied[1]["reply"] = "The law is named in the next sentence, so the text stays."
        self.assertEqual(page.intake(self.paper, replied, "agent")["written"], ["N2"])
        self.assertEqual(self.noted()["heat/N2"]["reply"], replied[1]["reply"])
        self.assertEqual(page.intake(self.paper, replied, "agent")["written"], [])

    def test_replies_come_from_their_own_file(self):
        page.intake(self.paper, NOTES, "A. Author")
        reply = "Il est nommé à la phrase suivante, donc le texte reste."
        self.assertEqual(page.intake(self.paper, NOTES, "agent", {"N2": reply})["written"], ["N2"])
        self.assertEqual(self.noted()["heat/N2"]["reply"], reply)
        for replies, message in (({"N5": "A reply."}, "lacks, \\['N5'\\]"), ({"N1": " "}, "maps note ids"),
                                 (["N1"], "maps note ids")):
            with self.subTest(message), self.assertRaisesRegex(UsageError, message):
                page.intake(self.paper, NOTES, "agent", replies)

    def test_refusals(self):
        page.intake(self.paper, NOTES, "A. Author")
        edited = copy.deepcopy(NOTES)
        edited[0]["text"] = "Another note under the same id."
        unknown = copy.deepcopy(NOTES[:1])
        unknown[0].update(note="N7", version="v9")
        extra = [dict(NOTES[0], note="N8", colour="red")]
        twice = [dict(NOTES[0], note="N9"), dict(NOTES[0], note="N9")]
        for notes, message in ((edited, "differs from the note N1 in the record in \\['text'\\]"),
                               (unknown, "version v9, which the record does not hold"),
                               (extra, "unknown fields \\['colour'\\]"), (twice, "N9 is in the notes file twice")):
            with self.subTest(message), self.assertRaisesRegex(UsageError, message):
                page.intake(self.paper, notes, "A. Author")
        self.assertEqual(sorted(self.noted()), ["heat/N1", "heat/N2"])

    def test_a_note_from_a_page_keeps_its_page_key(self):
        """A note keeps in page_note the page's key of the note, and intake refuses the same note with another key.
        A note given without a page has no page_note in the record, and its page key is its note id,
        which seed writes."""
        key = "E20261218T100001000Z0a1b2c"
        keyed = [dict(NOTES[0], page_note=key), NOTES[1]]
        self.assertEqual(page.intake(self.paper, keyed, "A. Author"), {"written": ["N1", "N2"], "unchanged": []})
        noted = self.noted()
        self.assertEqual((noted["heat/N1"]["page_note"], "page_note" in noted["heat/N2"]), (key, False))
        self.assertEqual(page.intake(self.paper, keyed, "A. Author"), {"written": [], "unchanged": ["N1", "N2"]})
        self.assertEqual(page.intake(self.paper, [dict(NOTES[1], page_note="N2")], "A. Author"), {"written": [], "unchanged": ["N2"]})
        for other in ([dict(NOTES[0], page_note="E20261218T100001000Z999999")], [NOTES[0]], [dict(NOTES[1], page_note=key)]):
            with self.subTest(other[0].get("page_note")), self.assertRaises(UsageError):
                page.intake(self.paper, other, "A. Author")
        self.assertEqual(self.noted(), noted)
        docs = page.documents(self.paper)
        self.assertEqual((docs["notes/N1"]["page_note"], docs["notes/N2"]["page_note"]), (key, "N2"))
        db = PageDatabase()
        for batch in page.seed(self.paper)["batches"]:
            db.write(batch)
        self.assertEqual((db.docs["notes/N1"][0]["page_note"], db.docs["notes/N2"][0]["page_note"]), (key, "N2"))


class Seed(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pt-seed-"))
        self.paper = paper_copy(self.tmp / "paper")
        first_version(self.paper)
        page.intake(self.paper, NOTES, "A. Author")
        apply.apply(self.paper, ROUND1)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_new_page_shows_the_record(self):
        db = PageDatabase()
        result = page.seed(self.paper)
        for batch in result["batches"]:
            db.write(batch)
        self.assertEqual(result["counts"], {"notes": 2, "changes": 3, "versions": 1})
        self.assertEqual({c: db.count(c) for c in result["counts"]}, result["counts"])
        n1, c3 = db.docs["notes/N1"][0], db.docs["changes/C3"][0]
        self.assertEqual((n1["taken"], n1["answered_by"], db.docs["notes/N2"][0]["answered_by"]), (True, ["C1"], ["C2"]))
        # Notes recorded without a page key are named by their note ids.
        self.assertEqual((n1["page_note"], db.docs["notes/N2"][0]["page_note"]), ("N1", "N2"))
        self.assertEqual((c3["state"], c3["note"], c3["before_plain"].split()), ("undecided", None, ["and", "many", "other", "geometries"]))
        self.assertEqual([p["version"] for p in result["pdfs"]], ["v1"])

    def test_a_page_in_use_gets_only_what_differs(self):
        db = PageDatabase()
        for batch in page.seed(self.paper)["batches"]:
            db.write(batch)
        self.assertEqual(page.seed(self.paper, db.listing())["batches"], [])
        # The author writes a new note and two decisions on the page, as the page writes them, as events.
        note = dict(NOTES[0], note="N3", text="A third note.", created="2026-12-17T09:00:00.000Z")
        events = {"E20261217T090000000Z000001": dict(note, kind="note", ref="N3", at="2026-12-17T09:00:00.000Z")}
        for k, d in enumerate(FINALIZE, 2):
            events[f"E20261217T09000{k}000Z00000{k}"] = {"kind": "decision", "ref": d["change"], "at": f"2026-12-17T09:00:0{k}.000Z",
                                                        "decision": d["decision"], "note": d["note"]}
        db.write([{"op": "set", "path": f"events/{i}", "data": d} for i, d in events.items()])
        decide.decide(self.paper, page.pending(self.paper, events)["decisions"], "A. Author")
        result = page.seed(self.paper, {c: v for c, v in db.listing().items() if c != "events"})
        db.write(result["batches"][0])
        self.assertEqual(sorted(op["op"] + " " + op["path"] for op in result["batches"][0]), ["merge changes/C1", "merge changes/C2"])
        self.assertEqual((db.docs["changes/C1"][0]["state"], db.docs["changes/C2"][0]["state"]), ("rejected", "accepted"))
        self.assertEqual([n["note"] for n in page.pending(self.paper, events)["notes"]], ["N3"])
        self.assertEqual(page.pending(self.paper, events)["decisions"], [])
        self.assertEqual(page.seed(self.paper, {c: v for c, v in db.listing().items() if c != "events"})["batches"], [])

    def test_a_second_page_from_the_record_alone_has_the_same_counts(self):
        first, second = PageDatabase(), PageDatabase()
        for batch in page.seed(self.paper)["batches"]:
            first.write(batch)
        events = {"E20261217T090000000Z000001": dict(NOTES[0], note="N3", kind="note", ref="N3", at="2026-12-17T09:00:00.000Z")}
        page.intake(self.paper, page.pending(self.paper, events)["notes"], "A. Author")
        for batch in page.seed(self.paper, first.listing())["batches"]:
            first.write(batch)
        for batch in page.seed(self.paper)["batches"]:
            second.write(batch)
        for collection in ("notes", "changes", "versions"):
            self.assertEqual(second.count(collection), first.count(collection), collection)

    def test_the_page_address_is_recorded(self):
        self.assertIsNone(page.address(self.paper))
        with self.assertRaisesRegex(UsageError, "page --stage"):
            page.address(self.paper, "https://claude.ai/artifact/abc", "work account", "A. Author")
        page.stage(self.paper)
        page.address(self.paper, "https://claude.ai/artifact/abc", "work account", "A. Author")
        event = page.address(self.paper)
        self.assertEqual((event["key"], event["url"], event["account"], event["by"]),
                         ("heat/page", "https://claude.ai/artifact/abc", "work account", "A. Author"))
        with self.assertRaisesRegex(UsageError, "https URL"):
            page.address(self.paper, "http://example.org", "x")

    def test_a_page_published_from_an_older_page_file_is_outdated(self):
        staged = self.paper / ".papertracked" / "page.html"
        staged.write_text("the page of an earlier release", encoding="utf-8")
        page.address(self.paper, "https://claude.ai/artifact/abc", "work account")
        self.assertTrue(page.address(self.paper)["outdated"])
        # The round stages the plugin's page file, publishes it to the same address and records that.
        self.assertEqual(page.stage(self.paper), staged)
        self.assertEqual(staged.read_bytes(), (SCRIPTS.parent / "page" / "desk.html").read_bytes())
        page.address(self.paper, "https://claude.ai/artifact/abc", "work account")
        event = page.address(self.paper)
        self.assertEqual((event["url"], event["outdated"]), ("https://claude.ai/artifact/abc", False))

    def test_an_address_recorded_before_the_page_file_was_kept_is_outdated(self):
        name = record.paper_settings(self.paper)["paper"]
        record.write_op(self.paper, "page", "A. Author", [{"key": f"{name}/page", "event": "page",
                                                           "url": "https://claude.ai/artifact/abc", "account": "work"}])
        self.assertTrue(page.address(self.paper)["outdated"])

    def test_the_command_line(self):
        notes = self.tmp / "notes.json"
        notes.write_text(json.dumps([dict(NOTES[0], note="N4")]), encoding="utf-8")
        run = [sys.executable, str(SCRIPTS / "pt.py")]
        taken = subprocess.run(run + ["intake", "--paper", str(self.paper), "--notes", str(notes), "--by", "A. Author"],
                               capture_output=True, text=True, encoding="utf-8")
        seeded = subprocess.run(run + ["seed", "--paper", str(self.paper)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((taken.returncode, json.loads(taken.stdout)["written"]), (0, ["N4"]))
        self.assertEqual(json.loads(seeded.stdout)["counts"], {"notes": 3, "changes": 3, "versions": 1})
        notes.write_text(json.dumps(NOTES), encoding="utf-8")
        placed = subprocess.run(run + ["locate", "--paper", str(self.paper), "--notes", str(notes)],
                                capture_output=True, text=True, encoding="utf-8")
        # Both quotes now stand inside pending changes, as struck text and as the anchor of an insertion.
        self.assertEqual([(p["note"], p["outcome"], p["line_start"]) for p in json.loads(placed.stdout)],
                         [("N1", "found", 16), ("N2", "found", 17)])


if __name__ == "__main__":
    unittest.main()
