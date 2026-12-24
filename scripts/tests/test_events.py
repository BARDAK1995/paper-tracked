"""The page writes events and the record keeps them: the author fold, drain and fold of pt.py, and the page's fold."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import EXAMPLE, ROUND1, TESTS, paper_copy, run_pt, snapshot  # noqa: E402
from papertracked import UsageError, apply, page, record  # noqa: E402

NOTES = json.loads((EXAMPLE / "fixtures" / "notes1.json").read_text(encoding="utf-8"))
LEGACY_AT = "1970-01-01T00:00:00.000Z"


def at(k):
    return f"2026-12-18T10:{k // 60:02d}:{k % 60:02d}.000Z"


def eid(k):
    return "E" + at(k).replace("-", "").replace(":", "").replace(".", "") + f"{k:06x}"


def session():
    """One session of the author on a page that was in use before events: legacy notes and a decision, then new
    notes, an edit, a deletion, decisions, a decision changed and one taken back. A new note is named by the id of
    the event that creates it, and the page writes no account id."""
    ev = {
        "Lnotes0": {"kind": "legacy", "coll": "notes", "at": LEGACY_AT, "converted": at(0),
                    "docs": {"N3": dict(NOTES[0], note="N3", text="A legacy note.", created="2026-12-01T00:00:00.000Z")}},
        "Ldecisions0": {"kind": "legacy", "coll": "decisions", "at": LEGACY_AT, "converted": at(0),
                        "docs": {"C3": {"change": "C3", "decision": "rejected", "via": "finalize", "note": None}}},
    }
    first = {k: v for k, v in NOTES[1].items() if k != "note"}
    gone = {k: v for k, v in NOTES[0].items() if k != "note"}
    acts = [("note", eid(1), dict(first, text="First words.", created=at(1))),
            ("note", eid(1), {"text": "Second words."}),
            ("note", eid(3), dict(gone, text="To be deleted.", created=at(3))),
            ("note-deleted", eid(3), {}),
            ("decision", "C1", {"decision": "accepted", "note": None}),
            ("decision", "C1", {"decision": "rejected", "note": "keep the citation"}),
            ("decision", "C2", {"decision": "accepted", "note": None}),
            ("decision", "C2", {"decision": None, "note": None}),
            ("decision", "C3", {"decision": "accepted", "note": "after all"})]
    for k, (kind, ref, fields) in enumerate(acts, 1):
        ev[eid(k)] = dict(fields, kind=kind, ref=ref, at=at(k))
    return ev


def note_event(ident, when, text):
    """A note that a page of this release creates, named by its own event id."""
    return ident, dict({k: v for k, v in NOTES[0].items() if k != "note"}, kind="note", ref=ident, at=when, text=text)


def listing(path, events):
    path.write_text("".join(json.dumps({"notice": "data", "id": i, "data": d, "version": 1}) + "\n" for i, d in events.items()),
                    encoding="utf-8")
    return path


class Events(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pt-events-"))
        self.paper = paper_copy(self.tmp / "paper")
        record.write_op(self.paper, "version", "agent", [{"key": "heat/v1", "event": "version", "version": "v1",
                                                          "commit": None, "pdf_sha256": "0" * 64, "pages": 1}])
        page.intake(self.paper, NOTES, "A. Author")
        apply.apply(self.paper, ROUND1)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def acted(self):
        return [e for e in record.read_events(self.paper) if e["event"] == "acted"]

    def test_the_fold_is_the_last_action_on_each_note_and_change(self):
        state = page.fold(session())
        self.assertEqual(sorted(state["notes"]), sorted(["N3", eid(1)]))
        self.assertEqual((state["notes"][eid(1)]["text"], state["notes"][eid(1)]["quote"]), ("Second words.", NOTES[1]["quote"]))
        self.assertEqual({c: (d["decision"], d["note"]) for c, d in state["decisions"].items()},
                         {"C1": ("rejected", "keep the citation"), "C3": ("accepted", "after all")})

    def closed_notes(self):
        return {
            "Lnotes0": {"kind": "legacy", "coll": "notes", "at": LEGACY_AT, "converted": at(0),
                        "docs": {"N7": dict(NOTES[0], note="N7"), "N8": dict(NOTES[1], note="N8")}},
            eid(1): {"kind": "note", "at": at(1), "ref": "N7", "text": "Legacy edit."},
            eid(2): {"kind": "note-deleted", "at": at(2), "ref": "N8"},
            eid(3): {"kind": "note", "at": at(3), "ref": "N8", "text": "Stale legacy edit."},
            eid(4): note_event(eid(4), at(4), "Open briefly.")[1],
            eid(5): {"kind": "note-deleted", "at": at(5), "ref": eid(4)},
            eid(6): {"kind": "note", "at": at(6), "ref": eid(4), "text": "Stale new edit."},
            eid(7): {"kind": "note", "at": at(7), "ref": eid(99), "text": "Never created."},
            eid(8): note_event(eid(8), at(8), "Still open.")[1],
            eid(9): {"kind": "decision", "at": at(9), "ref": "C1", "decision": "accepted", "note": None},
        }

    def assert_actions(self, events):
        # A legacy collection is the sole action without a ref. The record stores that as null.
        expected = {**events, "Lnotes0": dict(events["Lnotes0"], ref=None)}
        self.assertEqual(len(self.acted()), len(events))
        self.assertEqual(record.author_events(self.acted()), expected)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_both_desks_and_python_keep_only_open_notes_even_after_a_late_edit(self):
        events = dict(reversed(list(self.closed_notes().items())))
        shown = page.view(events, {})
        self.assertEqual(list(shown["notes"]), ["N7", eid(8)])
        self.assertEqual(shown["notes"]["N7"]["text"], "Legacy edit.")
        self.assertEqual(shown["notes"]["N7"]["quote"], NOTES[0]["quote"])
        self.assertEqual(self.page_view(events, {}), shown)
        self.assertEqual(shown["decisions"]["C1"]["decision"], "accepted")
        self.assertEqual(page.drain(self.paper, events, "Author")["written"], len(events))
        self.assertEqual(page.drain(self.paper, events, "Author")["written"], 0)
        self.assert_actions(events)

    def test_recover_from_an_old_incomplete_notes_file_without_overwriting_it(self):
        events = self.closed_notes()
        work = self.paper / ".papertracked/work"
        work.mkdir(exist_ok=True)
        source = listing(work / "events.jsonl", events)
        old_notes = work / "notes.json"
        original = json.dumps([{"note": "N3", "page_note": eid(4), "text": "Stale new edit."}]).encode()
        old_notes.write_bytes(original)
        page.drain(self.paper, events, "Author")
        before = snapshot(self.paper)

        def fold(folder):
            return run_pt("fold", "--paper", self.paper, "--events", source,
                          "--notes", folder / "notes.json", "--decisions", folder / "decisions.json")

        failed = fold(work)
        self.assertEqual(failed.returncode, 2, failed)
        self.assertIn("notes", failed.stderr)
        self.assertEqual(snapshot(self.paper), before)
        fresh = work / "recovered"
        fresh.mkdir()
        result = fold(fresh)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"notes": 2, "decisions": 1, "late_actions": []})
        notes = json.loads((fresh / "notes.json").read_bytes())
        self.assertEqual([(n["note"], n["page_note"], n["text"]) for n in notes],
                         [("N3", "N7", "Legacy edit."), ("N4", eid(8), "Still open.")])
        decision, = json.loads((fresh / "decisions.json").read_bytes())
        self.assertEqual((decision["change"], decision["decision"]), ("C1", "accepted"))
        result = run_pt("intake", "--paper", self.paper, "--notes", fresh / "notes.json", "--by", "Author")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["written"], ["N3", "N4"])
        again = fold(fresh)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(again.stdout), {"notes": 0, "decisions": 1, "late_actions": []})
        self.assertEqual(old_notes.read_bytes(), original)
        self.assert_actions(events)

    def test_pending_gives_the_notes_the_record_lacks_and_decisions_on_undecided_changes(self):
        """pending numbers the notes the record lacks after its highest note, N2, and names each by its page key.
        An event on a note the record holds brings no note back: N1 is named by its note id, since it was recorded
        without a page key, and the two new notes by their page keys once intake has taken them."""
        ev = session()
        ev[eid(20)] = dict(NOTES[0], kind="note", ref="N1", at=at(20), text="An edit of a taken note.")
        got = page.pending(self.paper, ev)
        self.assertEqual([(n["note"], n["page_note"], n["text"]) for n in got["notes"]],
                         [("N3", "N3", "A legacy note."), ("N4", eid(1), "Second words.")])
        self.assertEqual([(d["change"], d["decision"], d["via"]) for d in got["decisions"]],
                         [("C1", "rejected", "finalize"), ("C3", "accepted", "finalize")])
        self.assertEqual([item["event"] for item in got["late_actions"]], [eid(20)])
        page.drain(self.paper, ev, "A. Author")
        page.intake(self.paper, got["notes"], "A. Author")
        noted = record.latest(record.read_events(self.paper))
        self.assertEqual([noted[(f"heat/{n}", "noted")].get("page_note") for n in ("N1", "N3", "N4")], [None, "N3", eid(1)])
        ev[eid(21)] = {"kind": "note", "ref": eid(1), "at": at(21), "text": "An edit after intake."}
        ev[eid(22)] = {"kind": "note", "ref": "N3", "at": at(22), "text": "An edit of the legacy note after intake."}
        self.assertEqual(page.pending(self.paper, ev)["notes"], [])
        self.assertEqual([e["event"] for e in page.pending(self.paper, ev)["late_actions"]], [eid(i) for i in (20, 21, 22)])

    def test_a_note_recorded_without_a_page_key_is_named_by_its_note_id(self):
        """A note of a 0.1.1 page whose round stopped between intake and seed is in the record without page_note,
        and its untaken document comes back through a legacy event. pending does not number it again, seed names
        it by its note id, and the view shows only the record's note."""
        page.intake(self.paper, [dict(NOTES[0], note="N7", text="Taken by a round of 0.1.1.")], "A. Author")
        untaken = dict(NOTES[0], note="N7", text="Taken by a round of 0.1.1.")
        ev = {"Lnotes0": {"kind": "legacy", "coll": "notes", "at": LEGACY_AT, "converted": at(0), "docs": {"N7": untaken}},
              eid(1): {"kind": "note", "ref": "N2", "at": at(1), "text": "An edit of a recorded note."}}
        self.assertEqual(page.pending(self.paper, ev)["notes"], [])
        docs = {path.partition("/")[2]: data for path, data in page.documents(self.paper).items() if path.startswith("notes/")}
        self.assertEqual({n: d.get("page_note") for n, d in docs.items()}, {"N1": "N1", "N2": "N2", "N7": "N7"})
        shown = page.view(ev, docs)["notes"]
        self.assertEqual((sorted(shown), shown["N7"]), (["N1", "N2", "N7"], docs["N7"]))

    def test_pending_numbers_new_notes_in_fold_order_after_the_highest_note_of_the_record(self):
        """Two notes saved at the same moment are two notes. They are numbered by at, then by id."""
        page.intake(self.paper, [dict(NOTES[0], note="N7", text="A note from a notes file.")], "A. Author")
        stamp = eid(5)[:-6]
        ev = dict([note_event(stamp + "bbbbbb", at(5), "Tab B."), note_event(stamp + "aaaaaa", at(5), "Tab A."),
                   note_event(eid(4), at(4), "Earlier.")])
        got = page.pending(self.paper, ev)["notes"]
        self.assertEqual([(n["note"], n["page_note"], n["text"]) for n in got],
                         [("N8", eid(4), "Earlier."), ("N9", stamp + "aaaaaa", "Tab A."), ("N10", stamp + "bbbbbb", "Tab B.")])
        self.assertEqual(page.pending(self.paper, ev)["notes"], got)

    def test_drain_writes_every_action_once(self):
        ev = session()
        self.assertEqual(page.drain(self.paper, ev, "A. Author"), {"events": 11, "written": 11})
        self.assertEqual(page.drain(self.paper, ev, "A. Author"), {"events": 11, "written": 0})
        late = dict(ev, **{eid(30): {"kind": "note-deleted", "ref": eid(1), "at": at(30)}})
        self.assertEqual(page.drain(self.paper, late, "A. Author")["written"], 1)
        acted = self.acted()
        self.assertEqual(sorted(e["page_event"] for e in acted), sorted(late))
        withdrawn = [e for e in acted if e["kind"] == "decision" and e["data"]["decision"] is None]
        self.assertEqual([(e["key"], e["ref"]) for e in withdrawn], [(f"heat/{eid(8)}", "C2")])
        record.export(self.paper)

    def test_a_listing_cannot_mask_a_conflicting_duplicate_id(self):
        first = {"kind": "decision", "ref": "C1", "decision": "accepted", "note": None, "at": at(1)}
        path = listing(self.tmp / "events.jsonl", {eid(1): first})
        row = path.read_bytes()
        path.write_bytes(row + row)
        self.assertEqual(page.read_listing(path), {eid(1): first})
        path.write_bytes(row + row.replace(b"accepted", b"rejected"))
        before = snapshot(self.paper)
        with self.assertRaisesRegex(UsageError, eid(1)):
            page.read_listing(path)
        for command, options in (("fold", []), ("drain", ["--by", "Author"])):
            done = run_pt(command, "--paper", self.paper, "--events", path, *options)
            self.assertEqual(done.returncode, 2)
            self.assertIn(eid(1), done.stderr)
            self.assertEqual(done.stdout, "")
        self.assertEqual(snapshot(self.paper), before)

    def test_a_drain_refuses_the_whole_batch_if_one_known_author_action_changed(self):
        first = {"kind": "decision", "ref": "C1", "decision": "accepted", "note": None, "at": at(1)}
        self.assertEqual(page.drain(self.paper, {eid(1): first}, "Author")["written"], 1)
        self.assertEqual(page.drain(self.paper, {eid(1): first}, "Author")["written"], 0)
        before = snapshot(self.paper)
        for different in (dict(first, decision="rejected"), dict(first, ref="C2"), dict(first, note="Changed"),
                          dict(first, at=at(2))):
            with self.subTest(changed=different):
                batch = dict([note_event(eid(3), at(3), "Unrelated."), (eid(1), different)])
                with self.assertRaisesRegex(UsageError, eid(1)):
                    page.drain(self.paper, batch, "Author")
                self.assertEqual(snapshot(self.paper), before)
        self.assertEqual(record.author_events(self.acted()), {eid(1): first})

    def test_drain_refuses_a_bad_id_and_an_unknown_kind(self):
        ev = session()
        with self.assertRaisesRegex(UsageError, "not letters and digits"):
            page.drain(self.paper, dict(ev, **{"E-1": {"kind": "note-deleted", "ref": eid(1), "at": at(40)}}), "A. Author")
        with self.assertRaisesRegex(UsageError, "the kind 'note-edited'"):
            page.drain(self.paper, dict(ev, **{"E1": {"kind": "note-edited", "ref": eid(1), "at": at(40)}}), "A. Author")
        self.assertEqual(self.acted(), [])

    def test_drain_and_fold_refuse_a_malformed_event_by_its_id(self):
        """Each malformed event gives a UsageError that names it, from page.fold, page.drain, pt.py fold and pt.py
        drain, and drain writes nothing."""
        bad = {"an unknown kind": {"kind": "note-edited", "ref": eid(1), "at": at(40)},
               "an at that is a number": {"kind": "note-deleted", "ref": eid(1), "at": 5},
               "an at that is a list": {"kind": "note-deleted", "ref": eid(1), "at": [at(40)]},
               "a legacy event of changes": {"kind": "legacy", "coll": "changes", "at": LEGACY_AT, "docs": {"C1": {"change": "C1"}}},
               "an empty legacy event of changes": {"kind": "legacy", "coll": "changes", "at": LEGACY_AT, "docs": {}},
               "legacy docs that are a list": {"kind": "legacy", "coll": "notes", "at": LEGACY_AT, "docs": []},
               "legacy docs that are missing": {"kind": "legacy", "coll": "decisions", "at": LEGACY_AT},
               "a note without ref": {"kind": "note", "at": at(40), "text": "No ref."},
               "a note with an empty ref": {"kind": "note", "ref": "", "at": at(40), "text": "Empty ref."},
               "a note-deleted with a number as ref": {"kind": "note-deleted", "ref": 5, "at": at(40)},
               "a decision with a null ref": {"kind": "decision", "ref": None, "at": at(40), "decision": "accepted", "note": None},
               "a decision that is neither accepted nor rejected": {"kind": "decision", "ref": "C1", "at": at(40), "decision": "maybe", "note": None},
               "a decision that is true": {"kind": "decision", "ref": "C1", "at": at(40), "decision": True, "note": None}}
        for what, event in bad.items():
            with self.subTest(what):
                ev = dict(session(), Ebad1=event)
                with self.assertRaisesRegex(UsageError, "Ebad1"):
                    page.fold(ev)
                with self.assertRaisesRegex(UsageError, "Ebad1"):
                    page.drain(self.paper, ev, "A. Author")
                self.assertEqual(self.acted(), [])
                events = listing(self.tmp / "bad.jsonl", ev)
                for args in (["fold", "--paper", str(self.paper), "--events", str(events)],
                             ["drain", "--paper", str(self.paper), "--events", str(events), "--by", "A. Author"]):
                    out = run_pt(*args)
                    self.assertEqual(out.returncode, 2, out.stderr)
                    self.assertIn("Ebad1", out.stderr)
                    self.assertNotIn("Traceback", out.stderr)
                self.assertEqual(self.acted(), [])

    def test_a_listing_with_a_document_too_large_to_list_is_refused_by_its_id(self):
        """db_list gives a document marked too large without its data. read_listing refuses it and names its id."""
        events = listing(self.tmp / "events.jsonl", session())
        with events.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"notice": "data", "id": "Ebig1", "version": 1, "tooLarge": True}) + "\n")
        with self.assertRaisesRegex(UsageError, "Ebig1"):
            page.read_listing(events)
        drained = run_pt("drain", "--paper", str(self.paper), "--events", str(events), "--by", "A. Author")
        self.assertEqual(drained.returncode, 2, drained.stderr)
        self.assertIn("Ebig1", drained.stderr)
        self.assertEqual(self.acted(), [])

    def test_the_command_line(self):
        events = listing(self.tmp / "events.jsonl", session())
        files = []
        for k in (1, 2):
            notes = self.tmp / f"n{k}.json"
            folded = run_pt("fold", "--paper", str(self.paper), "--events", str(events),
                            "--notes", str(notes), "--decisions", str(self.tmp / "d.json"))
            self.assertEqual((folded.returncode, json.loads(folded.stdout)), (0, {"notes": 2, "decisions": 2, "late_actions": []}), folded.stderr)
            files.append(notes.read_text(encoding="utf-8"))
        # Two runs on the same record and events give the same numbers.
        self.assertEqual(files[0], files[1])
        self.assertEqual([(n["note"], n["page_note"]) for n in json.loads(files[0])], [("N3", "N3"), ("N4", eid(1))])
        # The listing is complete when the skill has followed every nextCursor, so drain takes no count.
        counted = run_pt("drain", "--paper", str(self.paper), "--events", str(events), "--by", "A. Author", "--count", "11")
        self.assertEqual(counted.returncode, 2, counted.stdout)
        self.assertIn("--count", counted.stderr)
        self.assertEqual(self.acted(), [])
        drained = run_pt("drain", "--paper", str(self.paper), "--events", str(events), "--by", "A. Author")
        self.assertEqual((drained.returncode, json.loads(drained.stdout)), (0, {"events": 11, "written": 11}), drained.stderr)

    def page_view(self, events, notes):
        """The page's own view of events and of the documents of its notes collection, run by Node."""
        file = self.tmp / "in.json"
        file.write_text(json.dumps({"events": events, "notes": notes}), encoding="utf-8")
        views = []
        for host in ("hosted", "local"):
            html = self.tmp / (host + ".html")
            html.write_text(page.render(host), encoding="utf-8")
            out = subprocess.run(["node", str(TESTS / "fold_parity.js"), str(html), str(file)],
                                 capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(out.returncode, 0, out.stderr)
            views.append(json.loads(out.stdout))
        self.assertEqual(views[0], views[1])
        return views[0]

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_page_computes_the_same_fold(self):
        seeded = {"N1": dict(NOTES[0], taken=True, answered_by=["C1"])}
        ev = dict(session(), **{eid(20): dict(NOTES[0], kind="note", ref="N1", at=at(20), text="Not shown.")})
        self.assertEqual(self.page_view(ev, seeded), json.loads(json.dumps(page.view(ev, seeded))))
        # Two notes saved at the same moment, and a deletion that sorts before the note it deletes.
        stamp = eid(5)[:-6]
        ev = dict([note_event(stamp + "bbbbbb", at(5), "Tab B."), note_event(stamp + "aaaaaa", at(5), "Tab A."),
                   note_event(stamp + "cccccc", at(5), "Kept.")],
                  **{stamp + "000001": {"kind": "note-deleted", "ref": stamp + "cccccc", "at": at(5)}})
        self.assertEqual(self.page_view(ev, {}), json.loads(json.dumps(page.view(ev, {}))))
        self.assertEqual(sorted(page.view(ev, {})["notes"]), [stamp + "aaaaaa", stamp + "bbbbbb", stamp + "cccccc"])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_view_shows_taken_documents_and_hides_their_fold_notes(self):
        """A document of the notes collection is shown only when it has taken true, and it hides the fold note whose
        key is its page_note. An untaken document from a page before events reaches the view only through its legacy
        event, so its deletion hides it. Python and the page agree on each case."""
        old = dict(NOTES[0], note="N3", text="An old note.")
        converted = {"Lnotes0": {"kind": "legacy", "coll": "notes", "at": LEGACY_AT, "converted": at(0), "docs": {"N3": old}},
                     eid(1): {"kind": "note-deleted", "ref": "N3", "at": at(1)},
                     **dict([note_event(eid(2), at(2), "A new note.")])}
        taken = dict(NOTES[0], taken=True, answered_by=[], page_note=eid(1))
        made = dict([note_event(eid(1), at(1), "Taken into the record."), note_event(eid(2), at(2), "Still open.")])
        cases = {"an untaken document whose legacy note was deleted": (converted, {"N3": old}, [eid(2)]),
                 "an untaken document without events": ({}, {"N9": dict(NOTES[0], note="N9")}, []),
                 "a taken document with page_note": (made, {"N1": taken}, ["N1", eid(2)]),
                 "a taken legacy note": ({"Lnotes0": dict(converted["Lnotes0"])}, {"N1": dict(taken, page_note="N3")}, ["N1"]),
                 "a note recorded before page keys": ({"Lnotes0": dict(converted["Lnotes0"], docs={"N7": dict(old, note="N7")})},
                                                      {"N7": dict(taken, note="N7", page_note="N7")}, ["N7"])}
        for what, (events, notes, shown) in cases.items():
            with self.subTest(what):
                want = page.view(events, notes)
                self.assertEqual(sorted(want["notes"]), sorted(shown))
                for held in set(shown) & set(notes):
                    self.assertEqual(want["notes"][held], notes[held])
                self.assertEqual(self.page_view(events, notes), json.loads(json.dumps(want)))


if __name__ == "__main__":
    unittest.main()
