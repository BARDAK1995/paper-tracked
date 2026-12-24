"""An author can change a choice between a read, a write and a page refresh."""
import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import snapshot  # noqa: E402
from papertracked import UsageError, actions, apply, decide, local, page, record  # noqa: E402
from test_authority import AuthorityCase, rewind  # noqa: E402
from test_desk import annotation, event  # noqa: E402
from test_events import LEGACY_AT, listing  # noqa: E402
from test_integrity import build, choice, edit  # noqa: E402
from test_record import decided, noted  # noqa: E402


def stream(*events):
    return {entry["id"]: entry["data"] for entry in events}


def first_read():
    original = annotation(1)
    original["data"]["text"] = "Original note."
    accept = event(2, "decision", "C1", decision="accepted", note="Keep my wording.")
    return original, accept


def updates(ident):
    return (event(3, "note", ident, text="First revision."),
            event(4, "decision", "C1", decision="rejected", note="No, keep the original."),
            event(5, "decision", "C1", decision=None, note=None),
            event(6, "note", ident, text="Original note."),
            event(7, "decision", "C1", decision="accepted", note="Keep my wording."),
            event(8, "decision", "C1", decision="accepted", note="Please add a citation."),
            event(9, "note-deleted", ident))


class Late(AuthorityCase):
    def initial(self, name="paper", kind="hosted"):
        p = self.paper(name, kind)
        apply.apply(p, [edit()])
        self.assertEqual(build(p)["version"], "v1")
        return p

    def received(self, p, initial, *, by="Author"):
        self.assertEqual(page.drain(p, initial, by), {"events": len(initial), "written": len(initial)})
        offered = page.pending(p, initial)
        self.assertEqual(offered["late_actions"], [])
        return offered

    def take(self, p, offered):
        self.assertEqual(page.intake(p, offered["notes"], "Author")["written"], ["N1"])
        self.assertEqual(decide.decide(p, offered["decisions"], "Author")[0]["change"], "C1")
        self.assertEqual(build(p)["version"], "v2")

    def test_all_actions_before_the_read_are_used_once_and_have_exact_receipts(self):
        p = self.initial()
        original, accept = first_read()
        change, reject, undo, revert, again, words, deleted = updates(original["id"])
        raw = stream(words, reject, again, original, change, undo, accept, revert)
        offered = self.received(p, raw)
        note, = offered["notes"]
        decision, = offered["decisions"]
        note_ids = [e["id"] for e in (original, change, revert)]
        choice_ids = [e["id"] for e in (accept, reject, undo, again, words)]
        self.assertEqual((note["text"], note["seen_actions"]), ("Original note.", note_ids))
        self.assertEqual((decision["note"], decision["seen_actions"]), ("Please add a citation.", choice_ids))
        self.take(p, offered)
        page.intake(p, [note], "Author", {"N1": "Thanks."})
        self.assertEqual(page.drain(p, raw, "Author")["written"], 0)
        history = record.read_events(p)
        self.assertEqual([e["seen_actions"] for e in history if e["event"] == "noted"], [note_ids, note_ids])
        self.assertEqual([e["seen_actions"] for e in history if e["event"] == "decided"], [choice_ids])
        for row in history:
            if row["event"] in ("noted", "decided"):
                self.assertEqual(row["seen_sha256"], {
                    i: hashlib.sha256(json.dumps(raw[i], ensure_ascii=False, sort_keys=True,
                                                separators=(",", ":")).encode()).hexdigest()
                    for i in row["seen_actions"]})
        self.assertEqual(record.author_events(history), raw)
        self.assertEqual(page.pending(p, {}), {"notes": [], "decisions": [], "late_actions": []})
        page.drain(p, stream(deleted), "Author")
        self.assertEqual([a["event"] for a in page.pending(p, {})["late_actions"]], [deleted["id"]])

    def test_withdrawal_and_deletion_before_first_read_produce_no_work(self):
        p = self.initial()
        original, accept = first_read()
        later = updates(original["id"])
        offered = self.received(p, stream(original, accept, later[2], later[-1]))
        self.assertEqual(offered, {"notes": [], "decisions": [], "late_actions": []})
        self.assertEqual(decide.check(p)["pending"], ["C1"])
        self.assertEqual(len(record.author_events(record.read_events(p))), 4)

    def test_each_late_event_is_reported_even_if_the_author_undoes_or_returns_to_the_same_words(self):
        original, accept = first_read()
        later = updates(original["id"])
        initial = stream(original, accept)
        all_actions = stream(original, accept, *later)
        for timing in ("after-list", "after-fold", "before-seed", "after-seed"):
            with self.subTest(timing=timing):
                p = self.initial(timing)
                listing_read = dict(initial)
                remote = dict(listing_read)
                if timing == "after-list":
                    remote.update(all_actions)
                offered = self.received(p, listing_read)
                if timing == "after-fold":
                    remote.update(all_actions)
                self.take(p, offered)
                self.assertIn(b"Gamma", (p / "main.tex").read_bytes())
                if timing == "before-seed":
                    remote.update(all_actions)
                page.seed(p)
                if timing == "after-seed":
                    remote.update(all_actions)
                before = snapshot(p)
                result = page.pending(p, remote)
                self.assertEqual(snapshot(p), before)
                self.assertEqual((result["notes"], result["decisions"]), ([], []))
                self.assertEqual([row["event"] for row in result["late_actions"]], [e["id"] for e in later])
                last = record.latest(record.read_events(p))
                for row, item in zip(result["late_actions"], later):
                    target, kind = ("C1", "decided") if item["data"]["kind"] == "decision" else ("N1", "noted")
                    self.assertEqual(row, {"event": item["id"], "target": target, "kind": item["data"]["kind"],
                                           "action": item["data"], "applied": last["heat/" + target, kind],
                                           "uncertain": False})
                self.assertEqual(page.drain(p, remote, "Author")["written"], len(later))
                self.assertEqual(page.drain(p, remote, "Author")["written"], 0)
                self.assertEqual(page.pending(p, {}), result)
                self.assertEqual(page.pending(p, initial), result)
                self.assertEqual(record.author_events(record.read_events(p)), all_actions)
                self.assertEqual(record.export(p)[0]["state"], "accepted")
                self.assertEqual(sum(r["event"] == "decided" for r in record.read_events(p)), 1)

    def test_refresh_between_read_and_use_rejects_stale_or_undrained_inputs_including_equal_replays(self):
        original, accept = first_read()
        change, reject, undo, revert, again, words, deleted = updates(original["id"])
        for i, additional in enumerate(((change, reject), (deleted, undo), (change, revert, reject, again))):
            p = self.initial(str(i))
            initial = stream(original, accept)
            remote = stream(original, accept, *additional)
            old = page.pending(p, initial)
            self.assertEqual(old["notes"][0]["seen_actions"], [original["id"]])
            self.assertEqual(old["decisions"][0]["seen_actions"], [accept["id"]])
            for phase in ("before-drain", "after-refresh"):
                with self.subTest(sample=i, phase=phase):
                    if phase == "after-refresh":
                        self.received(p, remote)
                    before = snapshot(p)
                    with self.assertRaises(UsageError):
                        page.intake(p, old["notes"], "Author")
                    with self.assertRaises(UsageError):
                        decide.decide(p, old["decisions"], "Author")
                    self.assertEqual(snapshot(p), before)
            current = page.pending(p, remote)
            if deleted in additional:
                self.assertEqual((current["notes"], current["decisions"]), ([], []))
            else:
                self.take(p, current)
                self.assertEqual(page.pending(p, remote)["late_actions"], [])
        p = self.initial("words")
        previous = self.received(p, stream(original, accept))
        page.drain(p, stream(words), "Author")
        before = snapshot(p)
        with self.assertRaises(UsageError):
            decide.decide(p, previous["decisions"], "Author")
        self.assertEqual(snapshot(p), before)

    def test_decisions_only_cli_roundtrip_acknowledges_one_action_and_preserves_raw_history(self):
        p = self.initial()
        original, accept = first_read()
        first = stream(original, accept)
        note, rejection, undo = updates(original["id"])[:3]
        remote = stream(original, accept, note, rejection, undo)
        self.take(p, self.received(p, first))
        events = listing(self.root / "remote.jsonl", remote)
        out = self.root / "just-decisions.json"
        result = self.unmodified(p, "fold", "--events", events, "--decisions", out)
        self.assertEqual(json.loads(out.read_bytes()), [])
        self.assertEqual((result["notes"], result["decisions"]), (0, 0))
        names = [note["id"], rejection["id"], undo["id"]]
        self.assertEqual([item["event"] for item in result["late_actions"]], names)
        self.unmodified(p, "acknowledge", "--event", note["id"], "--by", "Author", refused=True)
        self.assertEqual(self.cli(p, "drain", "--by", "Author", "--events", events), {"events": 5, "written": 3})
        for invalid, author in (("Unknown", "Author"), (accept["id"], "Author"), (note["id"], " ")):
            self.unmodified(p, "acknowledge", "--event", invalid, "--by", author, refused=True)
        op = ("acknowledge", "--event", rejection["id"], "--by", "Author")
        self.unmodified(p, *op, "--target", "N1", refused=True)
        before = snapshot(p)
        self.assertEqual(self.cli(p, *op), {"acknowledged": rejection["id"], "written": 1})
        self.assertTrue(before.items() <= snapshot(p).items())
        self.assertEqual(self.unmodified(p, *op), {"acknowledged": rejection["id"], "written": 0})
        self.assertEqual(self.unmodified(p, "fold", "--events", events),
                         {**result, "late_actions": [result["late_actions"][0], result["late_actions"][2]]})
        self.assertEqual(self.unmodified(p, "status")["needs_build"], False)
        for item in (note, undo):
            self.assertEqual(self.cli(p, "acknowledge", "--event", item["id"], "--by", "Author")["written"], 1)
        self.assertEqual(self.unmodified(p, "fold", "--events", events), {"notes": 0, "decisions": 0, "late_actions": []})
        self.assertEqual(record.author_events(record.read_events(p)), remote)
        self.assertEqual(record.export(p)[0]["state"], "accepted")
        self.assertIn(b"Gamma", (p / "main.tex").read_bytes())

    def test_withdrawal_before_supersede_counts_as_seen_and_another_choice_afterwards_is_late(self):
        p = self.initial()
        original, accept = first_read()
        later = updates(original["id"])
        before = stream(accept, later[2])
        self.received(p, before)
        apply.apply(p, [edit(None, "Beta", replaces="C1")])
        result = page.pending(p, stream(later[4]))
        item, = result["late_actions"]
        self.assertEqual(item["applied"]["decision"], "superseded")
        self.assertEqual(item["applied"]["seen_actions"], list(before))
        self.assertEqual((item["target"], item["event"], item["uncertain"]), ("C1", later[4]["id"], False))
        self.assertEqual(record.export(p)[0]["state"], "superseded")
        self.assertEqual(decide.check(p)["pending"], ["C2"])

    def test_status_distinguishes_an_unanswered_note_from_an_unfinished_build(self):
        p = self.initial()
        one, two, three = (noted(n) for n in (1, 2, 3))
        record.write_op(p, "intake", "Author", [dict(one, tool="0.1.4")])
        record.write_op(p, "intake", "Author", [dict(two, reply="Answered."), three])
        apply.apply(p, [edit("outstanding", "remaining", note="N3")])
        self.assertEqual(build(p)["version"], "v2")
        rewind(p)
        for phase in ("before", "after"):
            with self.subTest(phase=phase):
                if phase == "after":
                    self.cli(p, "prepare")
                status = self.unmodified(p, "status")
                self.assertEqual(status["unfinished"], [])
                self.assertFalse(status["needs_build"])
                self.assertEqual(status.get("open_notes"), ["N1"])
        self.assertEqual(page.intake(p, [{k: v for k, v in one.items() if k != "event"}], "Author",
                                     {"N1": "Fixed."})["written"], ["N1"])
        status = self.unmodified(p, "status")
        self.assertTrue(status["needs_build"])
        self.assertEqual(status.get("open_notes"), [])

    def test_matching_014_actions_before_intake_and_decision_are_used_even_after_upgrade(self):
        p = self.initial()
        first, accept = first_read()
        edit_note, reject = updates(first["id"])[:2]
        actions_before = stream(first, accept, edit_note, reject)
        self.received(p, actions_before)
        doc = {k: v for k, v in first["data"].items() if k in page.NOTE_FIELDS}
        doc.update(note="N1", page_note=first["id"], text="First revision.")
        record.write_op(p, "intake", "Author", [dict(doc, event="noted", tool="0.1.4")])
        record.write_op(p, "decide", "Author", [dict(decided(1, "rejected", text="Alpha",
                                                            note="No, keep the original."), tool="0.1.4")])
        path = p / "main.tex"
        path.write_bytes(path.read_bytes().replace(rb"\chg{C1}{Alpha}{Gamma}", b"Alpha"))
        rewind(p)
        before = snapshot(record.record_dir(p))
        self.cli(p, "prepare")
        self.assertEqual(snapshot(record.record_dir(p)), before)
        self.assertEqual(page.pending(p, actions_before), {"notes": [], "decisions": [], "late_actions": []})
        docs = page.documents(p)
        for name, group in (("notes/N1", (first, edit_note)), ("changes/C1", (accept, reject))):
            self.assertEqual(set(docs[name]["review"]["seen"]), {e["id"] for e in group})
        self.assertEqual(page.intake(p, [doc], "Author", {"N1": "Reviewed."})["written"], ["N1"])
        self.assertEqual(page.pending(p, {})["late_actions"], [])
        with self.assertRaises(UsageError):
            actions.acknowledge(p, accept["id"], "Author")

    def test_matching_legacy_actions_are_not_confused_with_different_or_later_actions(self):
        original, accept = first_read()
        base = {k: v for k, v in original["data"].items() if k in page.NOTE_FIELDS}
        base.update(note="N1", page_note=original["id"], event="noted", tool="0.1.4")
        decision = dict(decided(1, text="Gamma", note="Keep my wording."), tool="0.1.4")
        for index, (note_delta, choice_delta, expected) in enumerate((
                ({"text": "Other."}, {}, [original]), ({"quote": "Other."}, {}, [original]),
                ({}, {"note": "Other."}, [accept]), ({}, {"decision": "rejected"}, [accept]))):
            with self.subTest(note=note_delta, choice=choice_delta):
                p = self.initial(str(index))
                self.received(p, stream(original, accept))
                record.write_op(p, "old", "Author", [dict(base, **note_delta), dict(decision, **choice_delta)])
                late = page.pending(p, {})["late_actions"]
                self.assertEqual([r["event"] for r in late], [e["id"] for e in expected])
        p = self.initial("later")
        self.received(p, stream(original, accept))
        record.write_op(p, "old", "Author", [base, decision])
        repeat_note, repeat_choice = updates(original["id"])[3:5]
        later = stream(repeat_note, repeat_choice)
        page.drain(p, later, "Author")
        record.write_op(p, "reply", "Author", [dict(base, reply="Answered.")])
        self.assertEqual([r["event"] for r in page.pending(p, {})["late_actions"]], list(later))
        docs = page.documents(p)
        self.assertEqual(docs["notes/N1"]["review"]["seen"], [original["id"]])
        self.assertEqual(docs["changes/C1"]["review"]["seen"], [accept["id"]])

    def test_old_history_without_proof_of_what_was_seen_is_explicitly_uncertain(self):
        p = self.initial()
        original, accept = first_read()
        raw = stream(original, accept)
        self.received(p, raw)
        for index, mode in enumerate(("no-ids", "ids-only")):
            row = dict(noted(1), page_note=original["id"])
            decision = decided(1)
            if mode == "ids-only":
                row["seen_actions"] = [original["id"]]
                decision["seen_actions"] = [accept["id"]]
            if index:
                p = self.initial(mode)
                self.received(p, raw)
            record.write_op(p, "old", "Author", [row, decision])
            result = page.pending(p, {})
            self.assertEqual([(late["target"], late["event"], late["uncertain"]) for late in result["late_actions"]],
                             [("N1", original["id"], True), ("C1", accept["id"], True)])

    def test_legacy_conversion_with_two_targets_requires_an_exact_acknowledgement(self):
        p = self.initial()
        record.write_op(p, "intake", "Author", [noted(1), noted(2)])
        raw = {"Lnotes0": {"kind": "legacy", "at": LEGACY_AT, "coll": "notes",
                           "docs": {"N1": {"text": "First."}, "N2": {"text": "Second."}}}}
        page.drain(p, raw, "Author")
        pending = page.pending(p, {})
        self.assertEqual([a["target"] for a in pending["late_actions"]], ["N1", "N2"])
        args = ("acknowledge", "--event", "Lnotes0", "--by", "Author")
        self.unmodified(p, *args, refused=True)
        self.assertEqual(self.cli(p, *args, "--target", "N2")["written"], 1)
        self.assertEqual(self.unmodified(p, *args, "--target", "N2")["written"], 0)
        self.assertEqual([a["target"] for a in page.pending(p, {})["late_actions"]], ["N1"])

    def test_manual_notes_and_chat_decisions_stay_distinct_from_later_desk_actions(self):
        p = self.initial()
        note = noted(1)
        del note["event"]
        self.assertEqual(len(note), 9)
        page.intake(p, [note], "Author")
        decide.decide(p, [choice()], "Author")
        late = event(3, "decision", "C1", decision="rejected", note="Changed my mind.")
        page.drain(p, stream(late), "Author")
        item, = page.pending(p, {})["late_actions"]
        self.assertEqual((item["event"], item["target"], item["uncertain"]), (late["id"], "C1", False))
        self.assertEqual(item["applied"]["via"], "chat")
        self.assertEqual(item["applied"]["seen_actions"], [])
        self.assertEqual(page.pending(p, {})["decisions"], [])

    def test_same_action_cannot_have_two_contents_on_a_listing_or_merged_read(self):
        p = self.initial()
        original, accept = first_read()
        self.received(p, stream(original, accept))
        tampered = {**accept, "data": dict(accept["data"], decision="rejected")}
        before = snapshot(p)
        with self.assertRaises(UsageError):
            page.pending(p, stream(tampered))
        with self.assertRaises(UsageError):
            page.drain(p, stream(tampered), "Author")
        self.assertEqual(snapshot(p), before)

    def test_a_correction_changes_the_seen_payload_and_returning_to_the_original_clears_only_that_item(self):
        p = self.initial()
        original, accept = first_read()
        raw = stream(original, accept)
        self.take(p, self.received(p, raw))
        before = snapshot(p)
        originals = {e["page_event"]: e for e in record.read_events(p) if e["event"] == "acted"}

        def correct(entry, data):
            ident = entry["id"]
            op = record.latest(record.read_events(p))["heat/" + ident, "acted"]
            replacement = {k: op[k] for k in ("event", "page_event", "kind", "ref", "at")}
            record.write_op(p, "fix", "Author", [{**replacement, "corrects": op["op"], "data": data}])

        correct(accept, {"decision": "rejected", "note": "Correction to the decision."})
        correct(original, dict(originals[original["id"]]["data"], text="Correction to the note."))
        changed = page.pending(p, {})["late_actions"]
        self.assertEqual([item["event"] for item in changed], [original["id"], accept["id"]])
        self.assertEqual(changed[0]["action"]["text"], "Correction to the note.")
        self.assertEqual(changed[1]["action"]["decision"], "rejected")
        self.assertEqual(changed[1]["applied"]["decision"], "accepted")
        correct(accept, originals[accept["id"]]["data"])
        self.assertEqual(page.pending(p, {})["late_actions"], [changed[0]])
        correct(original, originals[original["id"]]["data"])
        self.assertEqual(page.pending(p, {})["late_actions"], [])
        self.assertEqual(record.author_events(record.read_events(p)), raw)
        self.assertTrue(before.items() <= snapshot(p).items())

    def test_a_hosted_drain_cannot_write_an_impossible_local_authority(self):
        p = self.initial()
        original, accept = first_read()
        file = listing(self.root / "events.jsonl", stream(original, accept))
        self.unmodified(p, "drain", "--events", file, "--by", "local/" + "1" * 32, refused=True)
        self.assertEqual(self.unmodified(p, "status")["desk"], {"kind": "hosted"})
        self.assertEqual(self.cli(p, "drain", "--events", file, "--by", "Author")["written"], 2)

    def test_late_local_actions_reach_both_callers_and_a_retry_cannot_apply_twice(self):
        p = self.initial(kind="local")
        desk = local.PaperDesk(p)
        first, request = first_read()
        raw = stream(first, request)
        for item in (first, request):
            desk.act(item)
        pair = page.pending(p, {})
        self.take(p, pair)
        # A second copy of the same paper recorded a change before it saw the first copy's decision.
        later = updates(first["id"])[:2]
        page.drain(p, stream(*later), "local/" + desk.identity)
        result = self.unmodified(p, "inbox", host="claude")
        self.assertEqual(result, self.unmodified(p, "inbox", host="codex"))
        self.assertEqual((result["notes"], result["decisions"]), (0, 0))
        self.assertEqual([item["event"] for item in result["late_actions"]], [e["id"] for e in later])
        self.assertEqual(desk.snapshot()["events"], {**raw, **stream(*later)})
        with self.assertRaises(UsageError):
            page.intake(p, pair["notes"], "Author", {"N1": "Reply based on obsolete text."})
        with self.assertRaises(UsageError):
            decide.decide(p, pair["decisions"], "Author")
        self.assertEqual(actions.acknowledge(p, later[0]["id"], "Author")["written"], 1)
        page.intake(p, pair["notes"], "Author", {"N1": "Reviewed reply."})
        self.assertEqual([item["event"] for item in page.pending(p, {})["late_actions"]], [later[1]["id"]])
        self.assertEqual(len([e for e in record.read_events(p) if e["event"] == "decided"]), 1)


if __name__ == "__main__":
    unittest.main()
