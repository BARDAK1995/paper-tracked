"""The page as a view of the record: intake of notes and seed of a page."""
import copy
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import EXAMPLE, ROUND1, paper_copy, run_pt, snapshot  # noqa: E402
from papertracked import UsageError, apply, decide, page, record  # noqa: E402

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


def recorded_version(paper, number):
    """The historical PDF may be off disk. Each completed round still has its own version."""
    record.write_op(paper, "version", "agent", [{"event": "version", "version": f"v{number}",
                                               "commit": None, "pdf_sha256": f"{number:064x}", "pages": 1}])


class Intake(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pt-page-"))
        self.paper = paper_copy(self.tmp / "paper")
        recorded_version(self.paper, 1)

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
        recorded_version(self.paper, 2)
        db = PageDatabase()
        for batch in page.seed(self.paper)["batches"]:
            db.write(batch)
        self.assertEqual((db.docs["notes/N1"][0]["page_note"], db.docs["notes/N2"][0]["page_note"]), (key, "N2"))


class Seed(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pt-seed-"))
        self.paper = paper_copy(self.tmp / "paper")
        recorded_version(self.paper, 1)
        page.intake(self.paper, NOTES, "A. Author")
        apply.apply(self.paper, ROUND1)
        recorded_version(self.paper, 2)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_new_page_shows_the_record(self):
        db = PageDatabase()
        result = page.seed(self.paper)
        for batch in result["batches"]:
            db.write(batch)
        self.assertEqual(result["counts"], {"notes": 2, "changes": 3, "versions": 2})
        self.assertEqual({c: db.count(c) for c in result["counts"]}, result["counts"])
        n1, c3 = db.docs["notes/N1"][0], db.docs["changes/C3"][0]
        self.assertEqual((n1["taken"], n1["answered_by"], db.docs["notes/N2"][0]["answered_by"]), (True, ["C1"], ["C2"]))
        # Notes recorded without a page key are named by their note ids.
        self.assertEqual((n1["page_note"], db.docs["notes/N2"][0]["page_note"]), ("N1", "N2"))
        self.assertEqual((c3["state"], c3["note"], c3["before_plain"].split()), ("undecided", None, ["and", "many", "other", "geometries"]))
        self.assertEqual([p["version"] for p in result["pdfs"]], ["v1", "v2"])

    def refuse_page(self, db):
        original = snapshot(self.paper)
        listing = db.listing()
        before = copy.deepcopy(listing)
        with self.assertRaises(UsageError):
            page.seed(self.paper, listing)
        self.assertEqual(listing, before)
        self.assertEqual(snapshot(self.paper), original)

    def test_seed_stops_on_another_proposal_or_taken_note_despite_matching_pdfs(self):
        distinct = {
            "changes/C1": {"basis": "0" * 64, "change": "C2", "file": "other.tex", "line": 900,
                           "before_plain": "Other source.", "after_plain": "Other proposal.", "note": "N2",
                           "why": "Different intent."},
            "notes/N1": {"note": "N2", "text": "Another comment.", "quote": "another sentence",
                         "target": "figure", "version": "v2", "page": 2, "page_note": "N10",
                         "rects": [], "context_before": None, "context_after": None, "figures": ["Figure 2"]}}
        current = page.documents(self.paper)
        for path, fields in distinct.items():
            for field, value in fields.items():
                with self.subTest(document=path, field=field):
                    db = PageDatabase()
                    db.docs = {key: (copy.deepcopy(doc), 8) for key, doc in current.items()}
                    self.assertNotEqual(db.docs[path][0].get(field), value)
                    db.docs[path][0][field] = value
                    self.refuse_page(db)
        # A historical proposal may lack a digest. Its surviving text still matters.
        db = PageDatabase()
        old = dict(current["changes/C1"], after_plain="From the other computer.")
        old.pop("basis")
        db.docs["changes/C1"] = (old, 4)
        self.refuse_page(db)

    def test_a_published_choice_cannot_stay_on_an_undecided_card(self):
        earlier = shutil.copytree(self.paper, self.tmp / "decided")
        decide.decide(earlier, [{"change": "C1", "decision": "rejected", "via": "chat",
                                  "note": "Keep the original words."}], "Author")
        recorded_version(earlier, 3)
        decided = page.documents(earlier)["changes/C1"]
        current = page.documents(self.paper)["changes/C1"]
        self.assertEqual(decided["basis"], current["basis"])
        self.assertEqual((decided["state"], current["state"]), ("rejected", "undecided"))
        for field in (None, "decision_note", "review"):
            with self.subTest(old_field=field):
                old = decided if field is None else {**current, field: decided[field]}
                db = PageDatabase()
                db.docs["changes/C1"] = (old, 5)
                self.refuse_page(db)

    def test_a_published_version_ahead_of_this_computer_cannot_be_ignored(self):
        future = shutil.copytree(self.paper, self.tmp / "future")
        recorded_version(future, 3)
        db = PageDatabase()
        for batch in page.seed(future)["batches"]:
            db.write(batch)
        self.assertEqual(db.count("versions"), 3)
        self.assertEqual(page.seed(future, db.listing())["batches"], [])
        self.refuse_page(db)

    def test_seed_updates_a_matching_legacy_document_and_preserves_untaken_author_notes(self):
        db = PageDatabase()
        current = page.documents(self.paper)
        matching = current["changes/C1"].copy()
        matching.pop("basis")
        db.docs["changes/C1"] = (matching, 3)
        db.docs["notes/N1"] = (dict(NOTES[0], taken=True, answered_by=["C1"]), 5)
        old = dict(NOTES[0], note="N10", text="Take this one next.")
        db.docs["notes/N10"] = (copy.deepcopy(old), 4)
        db.docs["notes/N11"] = (dict(old, note="N11", taken=False), 6)
        result = page.seed(self.paper, db.listing())
        writes = {r["path"]: r for batch in result["batches"] for r in batch}
        self.assertTrue({"notes/N10", "notes/N11"}.isdisjoint(writes))
        for path, version in (("notes/N1", 5), ("changes/C1", 3)):
            self.assertEqual((writes[path]["op"], writes[path]["ifVersion"]), ("merge", version))
        for batch in result["batches"]:
            db.write(batch)
        self.assertEqual(db.docs["notes/N10"], (old, 4))
        self.assertEqual(db.docs["notes/N11"], (dict(old, note="N11", taken=False), 6))
        self.assertEqual(db.docs["changes/C1"][0], current["changes/C1"])
        self.assertEqual(db.docs["notes/N1"][0]["page_note"], "N1")
        self.assertEqual(page.seed(self.paper, db.listing())["batches"], [])
        self.assertEqual(page.intake(self.paper, NOTES, "Author", {"N1": "Clarified."})["written"], ["N1"])
        recorded_version(self.paper, 3)
        for batch in page.seed(self.paper, db.listing())["batches"]:
            db.write(batch)
        self.assertEqual(db.docs["notes/N1"][0]["reply"], "Clarified.")
        self.assertEqual(page.seed(self.paper, db.listing())["batches"], [])

    def test_only_the_archived_legacy_original_can_be_updated_to_a_taken_edited_note(self):
        created = dict(NOTES[0], note="N3", text="The original request.")
        events = {"Lnotes0": {"kind": "legacy", "coll": "notes", "at": "1970-01-01T00:00:00.000Z",
                              "converted": "2026-12-17T08:00:00.000Z", "docs": {"N3": created}},
                  "E20261217T090000000Z000001": {"kind": "note", "ref": "N3", "at": "2026-12-17T09:00:00.000Z",
                                                  "text": "The edited request."}}
        page.drain(self.paper, events, "Author")
        pending, = page.pending(self.paper, {})["notes"]
        self.assertEqual((pending["note"], pending["page_note"], pending["text"]), ("N3", "N3", "The edited request."))
        self.assertEqual(page.intake(self.paper, [pending], "Author")["written"], ["N3"])
        recorded_version(self.paper, 3)
        db = PageDatabase()
        for other in (dict(created, text="Unrelated."), dict(created, taken=True), dict(created, page=3)):
            db.docs["notes/N3"] = (other, 8)
            self.refuse_page(db)
        db.docs["notes/N3"] = (copy.deepcopy(created), 8)
        for batch in page.seed(self.paper, db.listing())["batches"]:
            db.write(batch)
        taken, revision = db.docs["notes/N3"]
        self.assertEqual(revision, 9)
        self.assertEqual((taken["page_note"], taken["taken"], taken["text"]), ("N3", True, "The edited request."))
        self.assertEqual(page.seed(self.paper, db.listing())["batches"], [])
        self.assertEqual(record.author_events(record.read_events(self.paper))["Lnotes0"]["docs"]["N3"], created)

    def test_a_page_in_use_gets_only_what_differs(self):
        db = PageDatabase()
        for batch in page.seed(self.paper)["batches"]:
            db.write(batch)
        self.assertEqual(page.seed(self.paper, db.listing())["batches"], [])
        # The author writes a new note and two decisions on the page, as the page writes them, as events.
        key = "E20261217T090000000Z000001"
        note = {field: value for field, value in NOTES[0].items() if field != "note"}
        events = {key: dict(note, kind="note", ref=key, text="A third note.", created="2026-12-17T09:00:00.000Z",
                            at="2026-12-17T09:00:00.000Z")}
        for k, d in enumerate(FINALIZE, 2):
            events[f"E20261217T09000{k}000Z00000{k}"] = {"kind": "decision", "ref": d["change"], "at": f"2026-12-17T09:00:0{k}.000Z",
                                                        "decision": d["decision"], "note": d["note"]}
        db.write([{"op": "set", "path": f"events/{i}", "data": d} for i, d in events.items()])
        page.drain(self.paper, events, "A. Author")
        decide.decide(self.paper, page.pending(self.paper, events)["decisions"], "A. Author")
        recorded_version(self.paper, 3)
        result = page.seed(self.paper, {c: v for c, v in db.listing().items() if c != "events"})
        db.write(result["batches"][0])
        self.assertEqual(sorted(op["op"] + " " + op["path"] for op in result["batches"][0]),
                         ["merge changes/C1", "merge changes/C2", "set versions/v3"])
        self.assertEqual((db.docs["changes/C1"][0]["state"], db.docs["changes/C2"][0]["state"]), ("rejected", "accepted"))
        self.assertEqual([n["note"] for n in page.pending(self.paper, events)["notes"]], ["N3"])
        self.assertEqual(page.pending(self.paper, events)["notes"][0]["page_note"], key)
        self.assertEqual(page.pending(self.paper, events)["decisions"], [])
        self.assertEqual(page.seed(self.paper, {c: v for c, v in db.listing().items() if c != "events"})["batches"], [])

    def test_a_second_page_from_the_record_alone_has_the_same_counts(self):
        first, second = PageDatabase(), PageDatabase()
        for batch in page.seed(self.paper)["batches"]:
            first.write(batch)
        events = {
            "Lnotes0": {"kind": "legacy", "coll": "notes", "at": "1970-01-01T00:00:00.000Z",
                        "converted": "2026-12-17T08:00:00.000Z", "docs": {"N3": dict(NOTES[0], note="N3")}},
            "E20261217T090000000Z000001": {"kind": "note", "ref": "N3", "at": "2026-12-17T09:00:00.000Z",
                                          "text": "The author's revised note."},
        }
        pending = page.pending(self.paper, events)["notes"]
        self.assertEqual([(n["note"], n["page_note"], n["text"]) for n in pending],
                         [("N3", "N3", "The author's revised note.")])
        page.drain(self.paper, events, "A. Author")
        page.intake(self.paper, pending, "A. Author")
        recorded_version(self.paper, 3)
        for batch in page.seed(self.paper, first.listing())["batches"]:
            first.write(batch)
        for batch in page.seed(self.paper)["batches"]:
            second.write(batch)
        for collection in ("notes", "changes", "versions"):
            self.assertEqual(second.count(collection), first.count(collection), collection)
        self.assertEqual(second.count("notes"), 3)
        self.assertEqual(second.docs["notes/N3"][0], first.docs["notes/N3"][0])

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
        with patch.object(record, "__version__", "0.1.3"):
            record.write_op(self.paper, "page", "agent", [{"event": "page", "account": "work account",
                "file": hashlib.sha256(staged.read_bytes()).hexdigest(), "url": "https://claude.ai/artifact/abc"}])
        self.assertTrue(page.address(self.paper)["outdated"])
        # The round stages the plugin's page file, publishes it to the same address and records that.
        self.assertEqual(page.stage(self.paper), staged)
        self.assertEqual(staged.read_bytes(), page.render("hosted").encode("utf-8"))
        page.address(self.paper, "https://claude.ai/artifact/abc", "work account")
        event = page.address(self.paper)
        self.assertEqual((event["url"], event["outdated"]), ("https://claude.ai/artifact/abc", False))

    def test_an_address_recorded_before_the_page_file_was_kept_is_outdated(self):
        name = record.paper_settings(self.paper)["paper"]
        with patch.object(record, "__version__", "0.1.0"):
            record.write_op(self.paper, "page", "A. Author", [{"key": f"{name}/page", "event": "page",
                                                               "url": "https://claude.ai/artifact/abc", "account": "work"}])
        self.assertTrue(page.address(self.paper)["outdated"])

    def test_only_a_newer_release_with_different_bytes_can_recommend_republication(self):
        for published, installed, newer in (("0.1.3", "0.2.0", True), ("0.2.0", "0.2.0", False),
                                            ("0.10.0", "0.2.0", False), ("0.2.0", "0.10.0", True),
                                            ("1.0.0", "0.12.9", False), ("0.2.9", "0.2.10", True)):
            for changed in (False, True):
                with self.subTest(published=published, installed=installed, changed=changed):
                    # The rendered HTML also includes the engine's version.
                    with patch.object(page, "__version__", installed):
                        staged = page.stage(self.paper)
                        installed_sha = hashlib.sha256(staged.read_bytes()).hexdigest()
                    if changed:
                        staged.write_bytes(staged.read_bytes() + b"\n<!-- This copy differs. -->\n")
                    with patch.object(record, "__version__", published):
                        record.write_op(self.paper, "page", "agent", [{"event": "page", "account": "author",
                            "file": hashlib.sha256(staged.read_bytes()).hexdigest(), "url": "https://example.org/desk"}])
                    before = snapshot(self.paper)
                    with patch.object(page, "__version__", installed):
                        result = page.address(self.paper)
                    self.assertEqual(result["tool"], published)
                    self.assertEqual(result["file"] != installed_sha, changed)
                    self.assertIs(result["outdated"], changed and newer)
                    self.assertEqual(snapshot(self.paper), before)

    def test_a_missing_or_unrecognized_publisher_release_preserves_the_page_and_warns(self):
        for value in (None, "", "unknown", "0.1", "0.1.3-rc1", 7):
            with self.subTest(tool=value):
                op = record.write_op(self.paper, "page", "Author", [{"event": "page", "file": "a" * 64,
                                      "url": "https://example.org/desk", "account": "author"}])
                # Historical fixture, including records predating the tool field.
                row = json.loads(op.read_bytes())
                if value is None:
                    del row["tool"]
                else:
                    row["tool"] = value
                op.write_bytes((json.dumps(row) + "\n").encode())
                before = snapshot(self.paper)
                printed = run_pt("page", "--paper", self.paper)
                self.assertEqual(printed.returncode, 0, printed.stderr)
                result = json.loads(printed.stdout)
                self.assertIs(result["outdated"], False)
                self.assertIn("release", result["warning"].lower())
                self.assertEqual(result["url"], row["url"])
                self.assertEqual(snapshot(self.paper), before)

    def test_the_command_line(self):
        notes = self.tmp / "notes.json"
        notes.write_text(json.dumps([dict(NOTES[0], note="N4")]), encoding="utf-8")
        taken = run_pt("intake", "--paper", str(self.paper), "--notes", str(notes), "--by", "A. Author")
        self.assertEqual((taken.returncode, json.loads(taken.stdout)["written"]), (0, ["N4"]))
        recorded_version(self.paper, 3)
        seeded = run_pt("seed", "--paper", str(self.paper))
        self.assertEqual(seeded.returncode, 0, seeded.stderr)
        self.assertEqual(json.loads(seeded.stdout)["counts"], {"notes": 3, "changes": 3, "versions": 3})
        notes.write_text(json.dumps(NOTES), encoding="utf-8")
        placed = run_pt("locate", "--paper", str(self.paper), "--notes", str(notes))
        # Both quotes now stand inside pending changes, as struck text and as the anchor of an insertion.
        self.assertEqual([(p["note"], p["outcome"], p["line_start"]) for p in json.loads(placed.stdout)],
                         [("N1", "found", 16), ("N2", "found", 17)])


if __name__ == "__main__":
    unittest.main()
