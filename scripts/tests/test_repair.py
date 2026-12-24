"""Rejoin two independent paper copies using only original operations and explicit author choices."""
import hashlib
import json
import shutil
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import link_directory, snapshot  # noqa: E402
from papertracked import UsageError, apply, decide, local, page, record, repair  # noqa: E402
from test_authority import AuthorityCase, FIRST, SECOND, THIRD, asset, digest, rewind  # noqa: E402
from test_desk import event  # noqa: E402
from test_integrity import TAIL, build, choice, edit, older_copy, source_pair  # noqa: E402
from test_late_actions import stream  # noqa: E402
from test_record import noted  # noqa: E402

NORTH = rb"\chg{C2}{Alpha}{North}"
SOUTH = rb"\chg{C2}{Bravo}{South}"


def identity(row):
    data = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def originals(p):
    inputs = [p / "main.tex", p / "tracked.sty", p / ".papertracked/paper.json",
              *record.record_dir(p).glob("*.jsonl")]
    return {q.relative_to(p).as_posix(): q.read_bytes() for q in inputs}


def append_files(dest, src):
    for source in record.record_dir(src).glob("*.jsonl"):
        target = record.record_dir(dest) / source.name
        if target.exists():
            if target.read_bytes() != source.read_bytes():
                raise AssertionError("The two machines have different bytes for the same operation")
        else:
            target.write_bytes(source.read_bytes())


def request(n, word, replacement, version="v1"):
    return event(n, "note", text="Use " + replacement, quote=word, target="text", version=version, page=1,
                 rects=[{"p": 1, "x": .1, "y": .1, "w": .1, "h": .1}],
                 context_before="", context_after=".", reply=None)


class TwoPapers(AuthorityCase):
    def joined(self, name="merged", kind="hosted", *, both=False, identical=False, later=False):
        base = self.paper(name + "-original", kind)
        main = base / "main.tex"
        main.write_bytes(main.read_bytes().replace(TAIL.encode(), b".\nBravo.\nCharlie.\nDelta."))
        apply.apply(base, [edit("Charlie", "Existing")])
        self.assertEqual(build(base, FIRST)["version"], "v1")
        self.first = request(1, "Alpha", "North")
        self.second = request(2, "Bravo", "South")
        if identical:
            self.second = request(2, "Alpha", "North")
        self.north = shutil.copytree(base, self.root / (name + "-north"))
        self.south = shutil.copytree(base, self.root / (name + "-south"))
        for paper, item, pdf in ((self.north, self.first, SECOND), (self.south, self.second, THIRD)):
            if kind == "local":
                self.assertEqual(local.PaperDesk(paper).act(item)["written"], 1)
            else:
                self.assertEqual(page.drain(paper, stream(item), "Author")["written"], 1)
            note, = page.pending(paper, {})["notes"]
            self.assertEqual(page.intake(paper, [note], "Author")["written"], ["N1"])
            body = item["data"]
            proposal, = apply.apply(paper, [edit(body["quote"], body["text"][4:], note="N1")])
            self.assertEqual(proposal["change"], "C2")
            self.assertEqual(build(paper, pdf)["version"], "v2")
            self.assertEqual(decide.check(paper), {"pending": ["C1", "C2"], "problems": []})
        if later:
            self.southern_choice = event(3, "decision", "C2", decision="rejected", note="Reject South.")
            self.separate = event(4, "decision", "C1", decision="accepted", note="Keep Existing.")
            self.dependent = request(5, "Delta", "Another", version="v2")
            rows = record.latest(record.read_events(self.south))
            self.southern_choice["data"]["basis"] = identity(rows["heat/C2", "proposed"])
            self.separate["data"]["basis"] = identity(rows["heat/C1", "proposed"])
            self.dependent["data"]["basis"] = digest(THIRD)
            self.related = stream(self.southern_choice, self.separate, self.dependent)
            page.drain(self.south, self.related, "Author")
            received = page.pending(self.south, {})
            self.stale, = [d for d in received["decisions"] if d["change"] == "C2"]
            decide.decide(self.south, [self.stale], "Author")
            self.assertEqual(page.intake(self.south, received["notes"], "Author")["written"], ["N2"])
            apply.apply(self.south, [edit("Delta", "Another", note="N2")])
        p = shutil.copytree(self.north, self.root / name)
        append_files(p, self.south)
        self.north_ops = {e["op"] for e in record.raw_events(self.north)}
        self.south_ops = {e["op"] for e in record.raw_events(self.south)}
        self.assertEqual(len(self.north_ops & self.south_ops), 2)
        if not later:
            self.assertEqual(len(list(record.record_dir(p).glob("*.jsonl"))), 10)
        self.assertEqual(len(record.conflicts(record.raw_events(p))), 3)
        asset(p, THIRD).write_bytes(asset(self.south, THIRD).read_bytes())
        if both:
            path = p / "main.tex"
            path.write_bytes(path.read_bytes().replace(b"Bravo.", SOUTH + b"."))
        return p

    def select(self, report):
        return {"snapshot": report["snapshot"],
                "keep": [r["id"] for r in report["rows"] if r["event"]["op"] in self.north_ops],
                "aside": [r["id"] for r in report["rows"] if r["event"]["op"] not in self.north_ops]}

    def file(self, plan):
        path = self.root / "choices.json"
        path.write_bytes(json.dumps(plan).encode())
        return path

    def preview(self, p):
        report = self.unmodified(p, "repair")
        plan = self.select(report)
        preview = self.unmodified(p, "repair", "--choices", self.file(plan))
        self.assertRegex(preview["approval"], "^[0-9a-f]{64}$")
        self.assertIsInstance(preview["diff"], str)
        return plan, preview["approval"]

    def approve(self, p, plan, token, *, refused=False):
        return self.cli(p, "repair", "--choices", self.file(plan), "--approve", token, "--by", "Author",
                        refused=refused)

    def test_ten_operations_recover_on_either_desk_and_repeated_sync_preserves_both_originals(self):
        for desk in ("local", "hosted"):
            for both in (True, False):
                with self.subTest(desk=desk, both=both):
                    p = self.joined(desk + str(both), desk, both=both)
                    before = originals(p)
                    history = record.raw_events(p)
                    expected = [e for e in history if e["event"] in ("proposed", "noted", "version")
                                and e["key"].split("/")[1] in ("N1", "C2", "v2")]
                    self.assertEqual(len(expected), 6)
                    self.unmodified(p, "status", refused=True)
                    report = self.unmodified(p, "repair")
                    self.assertRegex(report["snapshot"], r"^[0-9a-f]{64}$")
                    self.assertEqual(len(report["conflicts"]), 3)
                    self.assertEqual(len(report["rows"]), len(expected))
                    self.assertEqual({r["id"]: r["event"] for r in report["rows"]},
                                     {identity(e): e for e in expected})
                    tags = [r for r in report["tags"] if r["change"] == "C2"]
                    self.assertEqual([r["text"].encode() for r in tags], [NORTH, SOUTH] if both else [NORTH])
                    for tag in tags:
                        self.assertEqual(tag["file"], "main.tex")
                        self.assertTrue(before["main.tex"].decode().startswith(tag["text"], tag["start"]))
                    plan = self.select(report)
                    preview = self.unmodified(p, "repair", "--choices", self.file(plan))
                    if both:
                        self.assertIn("-" + SOUTH.decode() + ".", preview["diff"])
                        self.assertIn("+Bravo.", preview["diff"])
                    else:
                        self.assertEqual(preview["diff"], "")
                    original_clone = shutil.copytree(p, self.root / (p.name + "-second"))
                    result = self.approve(p, plan, preview["approval"])
                    self.assertEqual(result["written"], 1)
                    self.assertEqual(result["backup"], f".papertracked/work/repairs/{preview['approval']}/original")
                    for name, data in before.items():
                        self.assertEqual((p / result["backup"] / name).read_bytes(), data)
                        if name != "main.tex":
                            self.assertEqual((p / name).read_bytes(), data)
                    self.assertEqual((p / "main.tex").read_bytes(), (self.north / "main.tex").read_bytes())
                    self.assertEqual(record.raw_events(p)[:-1], history)
                    resolution = record.raw_events(p)[-1]
                    self.assertEqual((resolution["event"], resolution["by"]), ("resolved", "Author"))
                    self.assertEqual(set(resolution["aside"]), set(plan["aside"]))
                    self.assertEqual(set(resolution["keep"]), set(plan["keep"]))
                    rejoined = record.read_events(p)
                    self.assertEqual(rejoined, [e for e in history if identity(e) not in plan["aside"]] + [resolution])
                    self.assertEqual(self.unmodified(p, "repair")["rows"], [])
                    self.assertEqual(self.unmodified(p, "repair")["conflicts"], [])
                    self.assertTrue(self.unmodified(p, "status")["needs_build"])
                    self.assertEqual(resolution.get("sources"), {
                        "main.tex": source_pair(before["main.tex"], (p / "main.tex").read_bytes())})
                    self.assertEqual(decide.check(p), {"pending": ["C1", "C2"], "problems": []})
                    self.assertEqual(record.export(p)[1]["proposed"]["after_plain"], "North")
                    note, = page.pending(p, {})["notes"]
                    self.assertEqual((note["note"], note["page_note"], note["text"]), ("N2", self.second["id"], "Use South"))
                    self.assertEqual([asset(p, data).read_bytes() for data in (FIRST, SECOND, THIRD)], [FIRST, SECOND, THIRD])
                    self.assertEqual(page.documents(p)["versions/v2"]["pdf_sha256"], digest(SECOND))
                    if desk == "local":
                        self.assertEqual(local.PaperDesk(p).pdf("v2"), SECOND)
                    after = snapshot(p)
                    self.assertEqual(self.approve(p, plan, preview["approval"])["written"], 0)
                    self.assertEqual(snapshot(p), after)
                    append_files(original_clone, p)
                    (original_clone / "main.tex").write_bytes((p / "main.tex").read_bytes())
                    self.assertEqual(record.read_events(original_clone), rejoined)
                    self.assertEqual(record.export(original_clone), record.export(p))
                    decide.decide(p, [choice("C1")], "Author")
                    self.assertEqual(record.export(p)[0]["state"], "accepted")
                    self.assertEqual(build(p, b"%PDF-1.5 resolved")["version"], "v3")
                    self.assertFalse(self.unmodified(p, "status")["needs_build"])
                    if desk == "hosted":
                        published = {"versions": [{"id": "v2", "version": 1,
                                                   "data": {"asset": "south.pdf", "pdf_sha256": digest(THIRD)}}]}
                        with self.assertRaises(UsageError):
                            page.seed(p, published)

    def test_approval_records_the_entire_source_snapshot_even_when_the_diff_is_empty(self):
        for both in (False, True):
            with self.subTest(both=both):
                p = self.joined(str(both), both=both)
                extra = p / "sections/other.tex"
                extra.parent.mkdir()
                extra.write_bytes(b"Unchanged.\r\n")
                main = p / "main.tex"
                sources = (main, extra)
                before = {path: path.read_bytes() for path in sources}
                stamps = {path: (path.stat().st_ino, path.stat().st_mtime_ns) for path in sources}
                plan, token = self.preview(p)
                self.assertEqual(self.approve(p, plan, token)["written"], 1)
                for path in ([extra] if both else sources):
                    self.assertEqual((path.stat().st_ino, path.stat().st_mtime_ns), stamps[path])
                    self.assertEqual(path.read_bytes(), before[path])
                self.assertEqual(record.raw_events(p)[-1].get("sources"), {
                    path.relative_to(p).as_posix(): source_pair(before[path], path.read_bytes()) for path in sources})
                self.assertEqual(decide.check(p), {"pending": ["C1", "C2"], "problems": []})

    def test_reverting_to_a_text_found_only_in_an_archived_proposal_reports_the_repair(self):
        p = self.joined(both=True)
        plan, token = self.preview(p)
        self.assertEqual(self.approve(p, plan, token)["written"], 1)
        resolution = record.raw_events(p)[-1]
        self.assertEqual(resolution["event"], "resolved")
        path = p / "main.tex"
        path.write_bytes((self.south / "main.tex").read_bytes())
        older_copy(self, p, resolution, pending=["C1", "C2"], other=["C2"])

    def test_a_repaired_record_cannot_silently_reuse_or_orphan_documents_on_the_published_desk(self):
        p = self.joined(later=True)
        self.assertEqual(build(self.south, b"%PDF-1.5 southern work")["version"], "v3")
        other = page.documents(self.south)
        plan, token = self.preview(p)
        self.assertEqual(self.approve(p, plan, token)["written"], 1)
        self.assertEqual(build(p, b"%PDF-1.5 repaired")["version"], "v3")
        current = page.documents(p)
        self.assertEqual(set(other) - set(current), {"changes/C3", "notes/N2"})
        self.assertNotEqual(other["changes/C2"]["basis"], current["changes/C2"]["basis"])
        self.assertNotEqual(other["notes/N1"]["page_note"], current["notes/N1"]["page_note"])
        original = snapshot(p)
        for path in ("changes/C2", "notes/N1", "changes/C3", "notes/N2"):
            with self.subTest(published=path):
                listing = {}
                for key, doc in {**current, path: other[path]}.items():
                    coll, ident = key.split("/")
                    listing.setdefault(coll, []).append({"id": ident, "version": 4, "data": doc})
                self.assertEqual([v["data"] for v in listing["versions"]],
                                 [doc for key, doc in current.items() if key.startswith("versions/")])
                with self.assertRaises(UsageError):
                    page.seed(p, listing)
                self.assertEqual(snapshot(p), original)

    def test_an_archived_choice_and_later_ids_cannot_transfer_to_the_other_passage(self):
        p = self.joined(later=True)
        report = self.unmodified(p, "repair")
        affected = [r["event"] for r in report["rows"]]
        acted = {e["page_event"] for e in affected if e["event"] == "acted"}
        self.assertEqual(acted, {self.southern_choice["id"], self.dependent["id"]})
        self.assertNotIn(self.separate["id"], acted)
        self.assertTrue({"heat/C3", "heat/N2"} <= {r["key"] for r in affected})
        plan, token = self.preview(p)
        self.assertEqual(self.approve(p, plan, token)["written"], 1)
        history = record.read_events(p)
        self.assertEqual(record.export(p)[1]["state"], "undecided")
        self.assertEqual(set(record.author_events(history)), {self.first["id"], self.second["id"], self.separate["id"]})
        before = snapshot(p)
        with self.assertRaises(UsageError):
            decide.decide(p, [self.stale], "Author")
        self.assertEqual(snapshot(p), before)
        pending = page.pending(p, self.related)
        self.assertEqual([e["change"] for e in pending["decisions"]], ["C1"])
        self.assertEqual([(e["note"], e["page_note"]) for e in pending["notes"]], [("N3", self.second["id"])])
        self.assertEqual(page.drain(p, self.related, "Author")["written"], 0)
        self.assertEqual(snapshot(p), before)
        decide.decide(p, pending["decisions"], "Author")
        self.assertEqual(record.export(p)[0]["state"], "accepted")
        self.assertEqual(apply.apply(p, [edit("Bravo", "South")])[0]["change"], "C4")
        self.assertEqual(decide.check(p)["pending"], ["C2", "C4"])


    def test_repair_cannot_transfer_a_proposal_to_the_wrong_note_with_the_same_id(self):
        p = self.joined()
        report = repair.repair(p)
        plan = self.select(report)
        for row in report["rows"]:
            if row["event"]["event"] == "noted":
                key = row["id"]
                source, target = ("keep", "aside") if key in plan["keep"] else ("aside", "keep")
                plan[source].remove(key)
                plan[target].append(key)
        self.unmodified(p, "repair", "--choices", self.file(plan), refused=True)

    def test_repair_cannot_attach_a_decision_to_a_different_proposal(self):
        p = self.joined(later=True)
        main = p / "main.tex"
        main.write_bytes(main.read_bytes().replace(NORTH, b"Bravo"))
        report = repair.repair(p)
        plan = self.select(report)
        for row in report["rows"]:
            e = row["event"]
            if e["event"] == "decided" or e.get("page_event") == self.southern_choice["id"]:
                plan["aside"].remove(row["id"])
                plan["keep"].append(row["id"])
        self.unmodified(p, "repair", "--choices", self.file(plan), refused=True)

    def test_repair_cannot_transfer_an_annotation_between_distinct_v2_pdfs(self):
        p = self.joined(later=True)
        report = repair.repair(p)
        plan = self.select(report)
        for row in report["rows"]:
            e = row["event"]
            if (e.get("note") == "N2" and e["event"] == "noted") or e.get("page_event") == self.dependent["id"]:
                plan["aside"].remove(row["id"])
                plan["keep"].append(row["id"])
        self.unmodified(p, "repair", "--choices", self.file(plan), refused=True)

    def test_unidentifiable_missing_edited_or_commented_winners_never_authorize_a_rewrite(self):
        for mode in ("missing", "different", "ambiguous", "comment", "duplicate"):
            with self.subTest(mode=mode):
                p = self.joined(mode, identical=mode == "ambiguous")
                source = p / "main.tex"
                replacement = {"missing": b"Alpha", "different": NORTH.replace(b"North", b"Unknown"),
                               "ambiguous": NORTH, "comment": b"% " + NORTH, "duplicate": NORTH + b" " + NORTH}[mode]
                source.write_bytes(source.read_bytes().replace(NORTH, replacement))
                report = self.unmodified(p, "repair")
                self.unmodified(p, "repair", "--choices", self.file(self.select(report)), refused=True)

    def test_complete_choices_and_exact_current_approval_are_both_required(self):
        p = self.joined(both=True)
        plan, approval = self.preview(p)
        source, reserved = plan["keep"], plan["aside"]
        unrelated = next(identity(r) for r in record.raw_events(p) if r["key"] == "heat/C1")
        for malformed in ({}, {**plan, "aside": []}, {**plan, "keep": source[:-1]},
                          {**plan, "aside": reserved + source[:1]}, {**plan, "aside": reserved + [unrelated]},
                          {**plan, "keep": source + reserved[:1], "aside": reserved[1:]},
                          {**plan, "keep": source[:-1], "aside": reserved + source[-1:]},
                          {**plan, "keep": [None]}, {**plan, "snapshot": "0" * 64},
                          {**plan, "extra": True}, {"snapshot": plan["snapshot"], "keep": reserved}):
            with self.subTest(payload=malformed):
                self.unmodified(p, "repair", "--choices", self.file(malformed), refused=True)
        file = self.file(plan)
        for args in (("--approve", approval, "--by", "Author"),
                     ("--choices", file, "--approve", approval),
                     ("--choices", file, "--approve", approval, "--by", "  "),
                     ("--choices", file, "--approve", "0" * 64, "--by", "Author"),
                     ("--choices", file, "--approve", "../outside", "--by", "Author")):
            self.unmodified(p, "repair", *args, refused=True)
        reversed_plan = dict(plan, keep=reserved, aside=source)
        another = self.unmodified(p, "repair", "--choices", self.file(reversed_plan))
        self.assertNotEqual(another["approval"], approval)
        self.unmodified(p, "repair", "--choices", self.file(reversed_plan),
                        "--approve", approval, "--by", "Author", refused=True)
        self.assertEqual(self.approve(p, reversed_plan, another["approval"])["written"], 1)
        self.assertEqual((p / "main.tex").read_bytes(), (self.south / "main.tex").read_bytes())
        self.assertEqual(record.export(p)[1]["proposed"]["after_plain"], "South")
        self.assertEqual(page.documents(p)["versions/v2"]["pdf_sha256"], digest(THIRD))
        self.assertEqual(page.pending(p, {})["notes"][0]["text"], "Use North")

    def test_stale_sources_settings_or_history_cannot_be_approved(self):
        for mode in ("source", "additional", "settings", "record", "macros"):
            p = self.joined(mode, both=True)
            plan, token = self.preview(p)
            if mode == "record":
                record.write_op(p, "page", "Author", [
                    {"event": "page", "url": "https://example.invalid/another", "account": "original"}])
            elif mode == "settings":
                settings = p / ".papertracked/paper.json"
                settings.write_bytes(settings.read_bytes() + b"\n")
            else:
                rel = {"source": "main.tex", "additional": "later.tex", "macros": "tracked.sty"}[mode]
                with (p / rel).open("ab") as out:
                    out.write(b"% author edit\n")
            with self.subTest(mode=mode):
                self.unmodified(p, "repair", "--choices", self.file(plan), "--approve", token, "--by", "Author",
                                refused=True)

    def test_markers_or_a_dangling_dependent_must_stop_before_any_write(self):
        p = self.joined(later=True)
        report = repair.repair(p)
        plan = self.select(report)
        dependent, = [r["id"] for r in report["rows"] if r["event"]["key"] == "heat/C3"]
        plan["aside"].remove(dependent)
        plan["keep"].append(dependent)
        self.unmodified(p, "repair", "--choices", self.file(plan), refused=True)
        source = p / "main.tex"
        source.write_bytes(b"<<<<<<< first\n" + source.read_bytes() + b"=======\nsecond\n>>>>>>> second\n")
        message = self.unmodified(p, "repair", refused=True)
        self.assertIn("merge", message.lower())


    def test_first_legacy_write_preserves_all_inputs_and_resumes_after_record_failure(self):
        p = self.joined(both=True)
        settings = rewind(p)
        plan, token = self.preview(p)
        prior = originals(p)
        history = record.raw_events(p)
        with patch.object(record, "save_op", side_effect=OSError("Interrupted record write")):
            with self.assertRaisesRegex(OSError, "Interrupted record write"):
                repair.repair(p, plan, token, "Author")
        self.assertEqual(record.raw_events(p), history)
        self.assertEqual((p / "main.tex").read_bytes(), prior["main.tex"])
        backup = p / ".papertracked/work/repairs" / token / "original"
        self.assertEqual({name: (backup / name).read_bytes() for name in prior}, prior)
        result = self.approve(p, plan, token)
        self.assertEqual(result["written"], 1)
        self.assertEqual(record.paper_settings(p), dict(settings, record_format=2, desk={"kind": "hosted"}))
        self.assertEqual(decide.check(p), {"pending": ["C1", "C2"], "problems": []})
        self.assertEqual(record.raw_events(p)[:-1], history)

    def test_restoring_a_partially_applied_repair_requires_the_backed_up_bytes(self):
        for mode in ("resumable", "author-edit", "damaged-backup"):
            with self.subTest(mode=mode):
                p = self.joined(mode, both=True)
                plan, token = self.preview(p)
                backed_up = originals(p)
                root = p / ".papertracked/work/repairs" / token / "original"
                for name, data in backed_up.items():
                    path = root / name
                    path.parent.mkdir(exist_ok=True, parents=True)
                    path.write_bytes(data)
                # Simulate an interruption after the approved source write and before the resolution file.
                main = p / "main.tex"
                main.write_bytes((self.north / "main.tex").read_bytes())
                if mode == "author-edit":
                    main.write_bytes(main.read_bytes() + b"% unrelated later edit\n")
                if mode == "damaged-backup":
                    (root / "main.tex").write_bytes(b"Unexpected content")
                if mode == "resumable":
                    self.assertEqual(self.approve(p, plan, token)["written"], 1)
                    self.assertEqual(record.export(p)[1]["proposed"]["after_plain"], "North")
                    event = record.raw_events(p)[-1]
                    self.assertEqual(event.get("sources"), {
                        "main.tex": source_pair(backed_up["main.tex"], main.read_bytes())})
                    self.assertEqual(decide.check(p), {"pending": ["C1", "C2"], "problems": []})
                else:
                    before = snapshot(p)
                    self.approve(p, plan, token, refused=True)
                    self.assertEqual(snapshot(p), before)

    def test_backup_cannot_escape_the_paper_or_replace_another_file(self):
        for mode in ("link", "different"):
            p = self.joined(mode, both=True)
            plan, token = self.preview(p)
            root = p / ".papertracked/work/repairs"
            outside = self.root / ("outside-" + mode)
            outside.mkdir()
            if mode == "link":
                link_directory(root, outside)
            else:
                path = root / token / "original/main.tex"
                path.parent.mkdir(parents=True)
                path.write_bytes(b"Someone else's backup")
            before = originals(p)
            self.approve(p, plan, token, refused=True)
            self.assertEqual(originals(p), before)
            self.assertEqual(snapshot(outside), {})
            if mode == "different":
                self.assertEqual(path.read_bytes(), b"Someone else's backup")

    def test_a_new_optional_resolution_field_is_readable_but_cannot_be_written_here(self):
        p = self.joined(kind="local", both=True)
        plan, approval = self.preview(p)
        self.assertEqual(self.approve(p, plan, approval)["written"], 1)
        path = record.operation_files(p)[-1]
        resolved = json.loads(path.read_bytes())
        self.assertEqual(resolved["event"], "resolved")
        future = dict(resolved, reason="Both computers reviewed.")
        with self.assertRaisesRegex(UsageError, "reason"):
            record.make_op(p, "repair", "Author", [future])
        for field, value in (("snapshot", None), ("aside", 1), ("approval", "0" * 64), ("diff_sha256", "a" * 64)):
            with self.subTest(field=field):
                changed = dict(resolved)
                if value is None:
                    del changed[field]
                else:
                    changed[field] = value
                path.write_bytes(json.dumps(changed).encode() + b"\n")
                with self.assertRaises(UsageError):
                    record.read_events(p)
        path.write_bytes(json.dumps(future).encode() + b"\n")
        before = snapshot(p)
        for command in ("check", "status", "inbox"):
            with self.subTest(command=command):
                self.unmodified(p, command)
        self.assertEqual(record.read_events(p)[-1], future)
        self.assertEqual(record.export(p)[1]["proposed"]["after_plain"], "North")
        self.assertEqual(snapshot(p), before)

    def test_note_identity_retains_the_published_fields_even_if_the_schema_grows(self):
        p = self.paper()
        build(p, FIRST)
        doc = dict(noted(1), quote="Alpha", text="Shorten \u03b1.", page_note="Enew")
        record.write_op(p, "intake", "Author", [doc])
        apply.apply(p, [edit(note="N1")])
        events = record.read_events(p)
        last = record.latest(events)
        row = last["heat/N1", "noted"]
        fields = ("note", "text", "quote", "target", "version", "page", "rects", "figures",
                  "context_before", "context_after")
        values = {k: doc.get(k) for k in fields}
        expected = identity(["Enew", values, digest(FIRST)])
        self.assertEqual(last["heat/C1", "proposed"]["basis"], expected)
        self.assertEqual(record.note_identity(row, last), expected)
        self.assertEqual(record.note_identity(dict(row, basis=digest(FIRST), reply="Done.")), expected)
        self.assertNotEqual(record.note_identity(dict(row, page_note="Eother"), last), expected)
        self.assertNotEqual(record.note_identity(dict(row, basis=digest(SECOND))), expected)
        for field in fields:
            with self.subTest(field=field):
                self.assertNotEqual(record.note_identity(dict(row, **{field: "different"}), last), expected)
        with patch.dict(record.SCHEMA["$defs"]["noted"]["properties"], color={"type": "string"}):
            self.assertEqual(record.conflicts(events), [])
            self.assertEqual(record.note_identity(row, last), expected)
            self.assertEqual(record.note_identity(dict(row, color="blue"), last), expected)

    def test_different_replies_need_a_repair_and_the_kept_reply_reaches_the_page(self):
        p = self.paper()
        build(p, FIRST)
        note = noted(1)
        del note["event"]
        page.intake(p, [note], "Author")
        side = shutil.copytree(p, self.root / "second")
        for copy, answer in ((p, "Glows."), (side, "Burns.")):
            self.assertEqual(page.intake(copy, [note], "Author", {"N1": answer})["written"], ["N1"])
            self.assertEqual(page.intake(copy, [note], "Author", {"N1": answer})["unchanged"], ["N1"])
            self.assertEqual(record.conflicts(record.read_events(copy)), [])
        append_files(p, side)
        before = snapshot(p)
        rows = [r for r in record.raw_events(p) if r["event"] == "noted"]
        self.assertEqual([r["reply"] for r in rows], [None, "Glows.", "Burns."])
        pdf, = [r for r in record.raw_events(p) if r["event"] == "version"]
        for a, b in (rows[1:], rows[:0:-1]):
            self.assertEqual(record.conflicts([pdf, rows[0], a, dict(b, reply=a["reply"])]), [])
            self.assertTrue(record.conflicts([pdf, rows[0], a, b]))
        self.assertTrue(any("N1" in problem for problem in decide.check(p)["problems"]))
        self.assertEqual(snapshot(p), before)
        report = repair.repair(p)
        self.assertEqual({r["id"] for r in report["rows"]}, {identity(r) for r in rows})
        plan = {"snapshot": report["snapshot"], "keep": list(map(identity, rows[:2])), "aside": [identity(rows[2])]}
        approval = repair.repair(p, plan)["approval"]
        self.assertEqual(repair.repair(p, plan, approval, "Author")["written"], 1)
        self.assertEqual(page.documents(p)["notes/N1"]["reply"], "Glows.")
        self.assertEqual(record.conflicts(record.read_events(p)), [])
        self.assertEqual([r for r in record.raw_events(p) if r["event"] == "noted"], rows)

    def test_opposite_confirmations_and_a_missing_original_never_silently_join(self):
        p = self.joined(both=True)
        side = shutil.copytree(p, self.root / "other-repair")
        plan, token = self.preview(p)
        reverse = dict(plan, keep=plan["aside"], aside=plan["keep"])
        opposite = self.unmodified(side, "repair", "--choices", self.file(reverse))["approval"]
        self.assertEqual(self.approve(side, reverse, opposite)["written"], 1)
        self.assertEqual(self.approve(p, plan, token)["written"], 1)
        missing = shutil.copytree(p, self.root / "missing")
        original = next(r for r in record.raw_events(missing) if identity(r) in plan["aside"])
        (record.record_dir(missing) / (original["op"] + ".jsonl")).unlink()
        self.unmodified(missing, "status", refused=True)
        with self.assertRaises(UsageError):
            record.read_events(missing)
        append_files(p, side)
        for command in ("status", "check", "repair"):
            with self.subTest(command=command):
                message = self.unmodified(p, command, refused=True).lower()
                self.assertIn("two repairs disagree", message)
                self.assertRegex(message, r"(?:go back|return|restore|recover|start).*complete copy")
                self.assertRegex(message, r"computer.*before.*(?:join|met|meet|merg|combin)")
        with self.assertRaises(UsageError):
            record.read_events(p)
        self.assertEqual(len([e for e in record.raw_events(p) if e["event"] == "resolved"]), 2)

    def test_malformed_choices_and_a_clean_paper_do_not_offer_a_repair(self):
        p = self.paper()
        before = snapshot(p)
        report = self.unmodified(p, "repair")
        self.assertEqual((report["rows"], report["tags"], report["conflicts"]), ([], [], []))
        for data in ([], None, False, {"snapshot": report["snapshot"], "keep": [], "aside": []}):
            self.unmodified(p, "repair", "--choices", self.file(data), refused=True)
        self.assertEqual(snapshot(p), before)


    def test_ambiguous_tags_need_explicit_unique_byte_matching_assignments_bound_to_the_approval(self):
        p = self.joined(identical=True)
        path = p / "main.tex"
        path.write_bytes(path.read_bytes().replace(b"Bravo.", NORTH + b"."))
        report = self.unmodified(p, "repair")
        plan = self.select(report)
        proposals = [row["id"] for row in report["rows"] if row["event"]["event"] == "proposed"]
        winner, = [row for row in proposals if row in plan["keep"]]
        loser, = [row for row in proposals if row in plan["aside"]]
        first, second = [tag for tag in report["tags"] if tag["change"] == "C2"]

        def binding(tag, row):
            return {"file": tag["file"], "start": tag["start"], "row": row}

        left, right = binding(first, winner), binding(second, loser)
        invalid = ([], [left], [left, left], [left, right, right], [left, binding(second, winner)],
                   [binding(first, loser), right], [left, dict(right, file="other.tex")],
                   [left, dict(right, start=right["start"] + 1)], [left, dict(right, row="a" * 64)])
        for tags in invalid:
            with self.subTest(tags=tags):
                self.unmodified(p, "repair", "--choices", self.file(dict(plan, tags=tags)), refused=True)
        selected = dict(plan, tags=[left, right])
        reversed_selection = dict(plan, tags=[binding(first, loser), binding(second, winner)])
        first_preview = self.unmodified(p, "repair", "--choices", self.file(selected))
        second_preview = self.unmodified(p, "repair", "--choices", self.file(reversed_selection))
        self.assertNotEqual(first_preview["approval"], second_preview["approval"])
        self.assertNotEqual(first_preview["diff"], second_preview["diff"])
        self.unmodified(p, "repair", "--choices", self.file(reversed_selection),
                        "--approve", first_preview["approval"], "--by", "Author", refused=True)
        self.assertEqual(self.approve(p, selected, first_preview["approval"])["written"], 1)
        self.assertIn(NORTH + b".\nAlpha.", path.read_bytes())
        self.assertEqual(path.read_bytes().count(NORTH), 1)
        self.assertEqual(decide.check(p), {"pending": ["C1", "C2"], "problems": []})
        self.assertEqual(self.approve(p, selected, first_preview["approval"])["written"], 0)
        self.unmodified(p, "repair", "--choices", self.file(reversed_selection),
                        "--approve", first_preview["approval"], "--by", "Author", refused=True)

    def test_after_repair_stale_actions_are_preserved_for_review_and_never_automatically_attached(self):
        for mode in ("bound", "legacy"):
            p = self.joined(mode)
            plan, token = self.preview(p)
            self.approve(p, plan, token)
            old = record.latest(record.raw_events(self.south))["heat/C2", "proposed"]
            stale = event(7, "decision", "C2", decision="rejected", note="Leave South alone.")
            wrong_pdf = request(8, "Delta", "South", version="v2")
            if mode == "bound":
                stale["data"]["basis"] = identity(old)
                wrong_pdf["data"]["basis"] = digest(THIRD)
            incoming = stream(stale, wrong_pdf)
            # The file came from the other copy before it had received the resolution.
            page.drain(self.south, incoming, "Author")
            old_choices = page.pending(self.south, {})
            inbox_copy = shutil.copytree(p, self.root / (mode + "-sync"))
            append_files(inbox_copy, self.south)
            read_only = snapshot(p)
            before = page.pending(p, incoming)
            self.assertEqual(snapshot(p), read_only)
            self.assertEqual(before["decisions"], [])
            self.assertEqual([n["page_note"] for n in before["notes"]], [self.second["id"]])
            self.assertEqual(len(before["late_actions"]), 2)
            for item, target, original in zip(before["late_actions"], ("C2", "v2"), (stale, wrong_pdf)):
                self.assertEqual((item["event"], item["action"], item["target"]), (original["id"], original["data"], target))
                self.assertIsNone(item["applied"])
                self.assertTrue(item["reason"].strip())
                self.assertIs(item["uncertain"], mode == "legacy")
            self.assertEqual(page.drain(p, incoming, "Author")["written"], 2)
            self.assertEqual(page.drain(p, incoming, "Author")["written"], 0)
            for joined in (p, inbox_copy):
                with self.subTest(mode=mode, paper=joined.name):
                    self.assertEqual(page.pending(joined, {}), before)
                    stored = record.author_events(record.read_events(joined))
                    self.assertTrue(all(stored[i] == a for i, a in incoming.items()))
                    unchanged = snapshot(joined)
                    with self.assertRaises(UsageError):
                        decide.decide(joined, old_choices["decisions"], "Author")
                    with self.assertRaises(UsageError):
                        page.intake(joined, old_choices["notes"], "Author")
                    self.assertEqual(snapshot(joined), unchanged)
                    for ident in incoming:
                        response = self.cli(joined, "acknowledge", "--event", ident, "--by", "Author")
                        self.assertEqual(response, {"acknowledged": ident, "written": 1})
                    clean = page.pending(joined, incoming)
                    self.assertEqual((clean["late_actions"], clean["decisions"]), ([], []))
                    self.assertEqual([n["page_note"] for n in clean["notes"]], [self.second["id"]])
                    current = record.latest(record.read_events(joined))["heat/C2", "proposed"]
                    confirmed = event(10, "decision", "C2", decision="accepted", note="I mean North.",
                                      basis=identity(current))
                    page.drain(joined, stream(confirmed), "Author")
                    now = page.pending(joined, {})["decisions"]
                    self.assertEqual([e["seen_actions"] for e in now], [[confirmed["id"]]])
                    decide.decide(joined, now, "Author")
                    self.assertEqual(record.export(joined)[1]["state"], "accepted")

    def test_a_local_desk_refuses_a_known_stale_post_and_accepts_only_the_confirmed_target(self):
        p = self.joined(kind="local")
        plan, token = self.preview(p)
        self.approve(p, plan, token)
        build(p, b"%PDF-1.5 resolved")
        desk = local.PaperDesk(p)
        old = record.latest(record.raw_events(self.south))["heat/C2", "proposed"]
        stale = event(7, "decision", "C2", decision="rejected", note="No.", basis=identity(old))
        wrong = request(8, "Delta", "South", version="v2")
        wrong["data"]["basis"] = digest(THIRD)
        before = snapshot(p)
        for item in (stale, wrong):
            with self.assertRaises(UsageError):
                desk.act(item)
        self.assertEqual(snapshot(p), before)
        actual = record.latest(record.read_events(p))["heat/C2", "proposed"]
        stale["data"]["basis"] = identity(actual)
        wrong["data"]["basis"] = digest(SECOND)
        for item in (stale, wrong):
            self.assertEqual(desk.act(item)["written"], 1)
        self.assertEqual([d["change"] for d in page.pending(p, {})["decisions"]], ["C2"])

    def competing_decisions(self, name, first, second, *, source="main.tex"):
        p = self.paper(name)
        if source != "main.tex":
            main = p / "main.tex"
            main.write_bytes(main.read_bytes().replace(b"Alpha", b"\\input{" + source.encode() + b"}"))
            (p / source).write_bytes(b"First.\nSecond.\nAlpha.\nFourth.\nFifth.\nLast.\n")
        apply.apply(p, [edit(file=source)])
        self.assertEqual(build(p, FIRST)["version"], "v1")
        tagged = (p / source).read_bytes()
        other = shutil.copytree(p, self.root / (name + "-other"))
        decide.decide(p, [first], "North")
        decide.decide(other, [second], "South")
        append_files(p, other)
        rows = record.raw_events(p)
        proposal, = [e for e in rows if e["event"] == "proposed"]
        decisions = [e for e in rows if e["event"] == "decided"]
        self.assertEqual(len(decisions), 2)
        self.assertEqual(len({e["op"] for e in decisions}), 2)
        self.assertEqual({e["basis"] for e in decisions}, {identity(proposal)})
        self.assertFalse(any("corrects" in e for e in decisions))
        return p, tagged, proposal, {e["by"]: e for e in decisions}

    def blocked_join(self, p):
        before = snapshot(p)
        self.assertTrue(record.conflicts(record.read_events(p)))
        self.assertTrue(decide.check(p)["problems"])
        for operation in (record.export, page.documents, lambda folder: page.pending(folder, {})):
            with self.assertRaises(UsageError):
                operation(p)
        self.unmodified(p, "status", refused=True)
        self.unmodified(p, "export", refused=True)
        report = self.unmodified(p, "repair")
        self.assertTrue(report["conflicts"])
        self.assertEqual(snapshot(p), before)
        return report

    def test_competing_settlements_of_one_shared_proposal_need_explicit_review_in_either_order(self):
        a = dict(choice(), note="Keep the change.")
        b = dict(choice("C1", "rejected"), note="Keep the change.")
        c = dict(choice(), note="Only for the first paragraph.")
        for i, (first, second) in enumerate(((a, b), (b, a), (a, c), (c, a))):
            with self.subTest(first=first, second=second):
                p, _, prop, choices = self.competing_decisions(str(i), first, second)
                raw = record.raw_events(p)
                before = originals(p)
                report = self.blocked_join(p)
                self.check_passages(p, [prop], report)
                self.assertEqual({r["id"]: r["event"] for r in report["rows"]},
                                 {identity(e): e for e in [prop, *choices.values()]})
                keep, lose = identity(choices["North"]), identity(choices["South"])
                plan = {"snapshot": report["snapshot"], "keep": [identity(prop), keep], "aside": [lose]}
                for kept, aside in (([identity(prop)], [keep, lose]), ([keep], [identity(prop), lose]),
                                    ([identity(prop), keep, lose], [])):
                    bad = {**plan, "keep": kept, "aside": aside}
                    self.unmodified(p, "repair", "--choices", self.file(bad), refused=True)
                preview = self.unmodified(p, "repair", "--choices", self.file(plan))
                self.check_passages(p, [prop], preview)
                self.assertEqual(preview["diff"], "")
                self.assertIn(b"Gamma" if first["decision"] == "accepted" else b"Alpha", before["main.tex"])
                result = self.approve(p, plan, preview["approval"])
                self.assertEqual(result["written"], 1)
                for path, data in before.items():
                    self.assertEqual((p / path).read_bytes(), data)
                    self.assertEqual((p / result["backup"] / path).read_bytes(), data)
                self.assertEqual(record.raw_events(p)[:-1], raw)
                self.assertEqual(self.unmodified(p, "repair")["conflicts"], [])
                self.assertEqual(decide.check(p), {"pending": [], "problems": []})
                self.assertEqual(record.raw_events(p)[-1].get("sources"), {
                    "main.tex": source_pair(before["main.tex"], before["main.tex"])})
                accepted, = record.export(p)
                self.assertEqual(accepted["state"], first["decision"])
                self.assertEqual(accepted["decided"], choices["North"])
                self.assertTrue(self.unmodified(p, "status")["needs_build"])
                self.assertEqual(self.approve(p, plan, preview["approval"])["written"], 0)
                self.assertEqual(build(p, SECOND)["version"], "v2")
                self.assertFalse(self.unmodified(p, "status")["needs_build"])

    def test_a_still_tagged_decision_conflict_or_changed_merged_text_cannot_be_auto_applied(self):
        p, tagged, prop, choices = self.competing_decisions("settled", choice(), choice("C1", "rejected"))
        source = p / "main.tex"
        settled = source.read_bytes()
        report = self.blocked_join(p)
        plan = {"snapshot": report["snapshot"], "keep": [identity(prop), identity(choices["North"])],
                "aside": [identity(choices["South"])]}
        preview = self.unmodified(p, "repair", "--choices", self.file(plan))
        source.write_bytes(settled.replace(b"Gamma", b"The author's amended passage"))
        self.assertNotEqual(source.read_bytes(), settled)
        self.unmodified(p, "repair", "--choices", self.file(plan),
                        "--approve", preview["approval"], "--by", "Author", refused=True)
        source.write_bytes(tagged)
        report = self.blocked_join(p)
        self.assertEqual([r["change"] for r in report["tags"]], ["C1"])
        self.unmodified(p, "repair", "--choices", self.file({**plan, "snapshot": report["snapshot"]}), refused=True)

    def test_agreement_and_a_real_correction_do_not_create_competing_decisions(self):
        for answer in ("accepted", "rejected"):
            agreed = dict(choice("C1", answer), note="Same reason.")
            p, _, _, _ = self.competing_decisions(answer, agreed, agreed)
            self.assertEqual(self.unmodified(p, "repair")["conflicts"], [])
            self.assertEqual(record.export(p)[0]["state"], answer)
            self.assertEqual(decide.check(p), {"pending": [], "problems": []})
            self.assertEqual(len([e for e in record.raw_events(p) if e["event"] == "decided"]), 2)
        p = self.paper("correction")
        apply.apply(p, [edit()])
        decide.decide(p, [dict(choice(), note="First reason.")], "Author")
        rows = record.raw_events(p)
        previous = rows[-1]
        change = {k: v for k, v in previous.items() if k not in ("key", "op", "by", "date", "tool")}
        for comment in ("Corrected reason.", "Final reason."):
            record.write_op(p, "fix", "Author", [dict(change, corrects=previous["op"], note=comment)])
            fixed = record.export(p)[0]["decided"]
            self.assertEqual((fixed["note"], fixed["corrects"]), (comment, previous["op"]))
            previous = fixed
        self.assertEqual(record.raw_events(p)[:len(rows)], rows)
        self.assertEqual(self.unmodified(p, "repair")["rows"], [])
        self.assertEqual(decide.check(p), {"pending": [], "problems": []})

    def check_passages(self, p, proposals, report):
        expected = {}
        for prop in proposals:
            path = p / prop["file"]
            lines = path.read_bytes().decode("utf-8").splitlines(keepends=True) if path.exists() else []
            n = prop["line"]
            start = max(n - 2, 1) if 1 <= n <= len(lines) else None
            text = "".join(lines[start - 1:n + 2]) if start is not None else ""
            key = identity(prop)
            expected[key] = dict(row=key, file=prop["file"], line=n, start_line=start, text=text)
        self.assertCountEqual(report["passages"], list(expected.values()))

    def test_passage_context_follows_the_actual_file_and_never_guesses_at_a_missing_line(self):
        p, _, prop, _ = self.competing_decisions("lines", choice(), choice("C1", "rejected"), source="part.tex")
        passage = p / "part.tex"
        lines = [f"manual line {n}\r\n" for n in range(1, prop["line"] + 5)]
        passage.write_bytes("".join(lines).encode())
        self.check_passages(p, [prop], self.unmodified(p, "repair"))
        self.assertEqual(prop["line"], 3)
        passage.write_bytes(b"shortened\r\n")
        self.check_passages(p, [prop], self.unmodified(p, "repair"))
        passage.unlink()
        self.check_passages(p, [prop], self.unmodified(p, "repair"))
        (p / "main.tex").unlink()
        self.unmodified(p, "repair", refused=True)

    def test_new_bound_rows_from_a_losing_copy_cannot_attach_to_reused_ids_after_repair(self):
        for kind, target, parent in (("decided", "C2", "proposed"), ("proposed", "N1", "noted"),
                                     ("noted", "v2", "version")):
            with self.subTest(kind=kind):
                p = self.joined(kind)
                plan, token = self.preview(p)
                self.assertEqual(self.approve(p, plan, token)["written"], 1)
                self.assertEqual(build(p, b"%PDF-1.5 verified resolution")["version"], "v3")
                self.assertFalse(self.unmodified(p, "status")["needs_build"])
                earlier = record.read_events(p)
                kept = record.latest(earlier)["heat/" + target, parent]
                path = p / "main.tex"
                winner = path.read_bytes()
                if kind == "decided":
                    decide.decide(self.south, [choice("C2")], "South")
                elif kind == "proposed":
                    apply.apply(self.south, [edit("Delta", "Separate", note="N1")])
                    path.write_bytes(winner.replace(b"Delta.", rb"\chg{C3}{Delta}{Separate}."))
                else:
                    note = noted(2, text="That PDF only", version="v2")
                    note.pop("event")
                    self.assertEqual(page.intake(self.south, [note], "South")["written"], ["N2"])
                stale = record.raw_events(self.south)[-1]
                self.assertEqual(stale["event"], kind)
                current = {"decided": lambda: identity(kept), "proposed": lambda: record.note_identity(kept),
                           "noted": lambda: kept["pdf_sha256"]}
                self.assertNotEqual(stale["basis"], current[kind]())
                append_files(p, self.south)
                raw = record.raw_events(p)
                originals_before = originals(p)
                report = self.blocked_join(p)
                self.assertEqual({r["id"]: r["event"] for r in report["rows"]},
                                 {identity(e): e for e in (kept, stale)})
                plan = {"snapshot": report["snapshot"], "keep": [identity(kept)], "aside": [identity(stale)]}
                invalid = {**plan, "keep": plan["aside"], "aside": plan["keep"]}
                self.unmodified(p, "repair", "--choices", self.file(invalid), refused=True)
                preview = self.unmodified(p, "repair", "--choices", self.file(plan))
                if kind == "proposed":
                    self.assertIn(r"-\chg{C3}{Delta}{Separate}.", preview["diff"])
                    self.assertIn("+Delta.", preview["diff"])
                else:
                    self.assertEqual(preview["diff"], "")
                saved = self.approve(p, plan, preview["approval"])
                self.assertEqual(saved["written"], 1)
                for name, data in originals_before.items():
                    self.assertEqual((p / saved["backup"] / name).read_bytes(), data)
                self.assertEqual(path.read_bytes(), winner)
                self.assertEqual(record.raw_events(p)[:-1], raw)
                self.assertEqual(record.read_events(p)[:-1], earlier)
                self.assertEqual(self.unmodified(p, "repair")["rows"], [])
                self.assertTrue(self.unmodified(p, "status")["needs_build"])
                self.assertEqual(decide.check(p), {"pending": ["C1", "C2"], "problems": []})
                self.assertEqual([row["state"] for row in record.export(p)], ["undecided", "undecided"])
                self.assertEqual(self.approve(p, plan, preview["approval"])["written"], 0)
                self.assertEqual(build(p, b"%PDF-1.5 checked again")["version"], "v4")
                self.assertFalse(self.unmodified(p, "status")["needs_build"])
                if kind == "proposed":
                    self.assertEqual(apply.apply(p, [edit("Delta", "New")])[0]["change"], "C4")

    def test_an_independent_later_proposal_survives_repair_and_a_misbound_author_action_is_still_reported(self):
        p = self.joined()
        plan, token = self.preview(p)
        self.assertEqual(self.approve(p, plan, token)["written"], 1)
        self.assertEqual(apply.apply(self.south, [edit("Delta", "Independent")])[0]["change"], "C3")
        path = p / "main.tex"
        path.write_bytes(path.read_bytes().replace(b"Delta.", rb"\chg{C3}{Delta}{Independent}."))
        append_files(p, self.south)
        self.assertEqual(self.unmodified(p, "repair")["rows"], [])
        self.assertEqual(decide.check(p), {"pending": ["C1", "C2", "C3"], "problems": []})
        stale = event(7, "decision", "C2", decision="rejected", note="South only.")
        stale["data"]["basis"] = identity(record.latest(record.read_events(self.south))["heat/C2", "proposed"])
        self.assertEqual(page.drain(p, stream(stale), "Author")["written"], 1)
        pending = page.pending(p, {})
        self.assertEqual(pending["decisions"], [])
        late, = pending["late_actions"]
        self.assertEqual((late["event"], late["action"], late["target"]), (stale["id"], stale["data"], "C2"))
        self.assertIsNone(late["applied"])
        self.assertEqual(record.export(p)[2]["proposed"]["after_plain"], "Independent")

    def test_reserved_note_numbers_cannot_be_reused_by_a_manual_intake(self):
        p = self.joined(later=True)
        plan, token = self.preview(p)
        self.assertEqual(self.approve(p, plan, token)["written"], 1)
        manual = noted(2, text="A new manual note on the first PDF.")
        manual.pop("event")
        before = snapshot(p)
        with self.assertRaises(UsageError):
            page.intake(p, [manual], "Author")
        self.assertEqual(snapshot(p), before)
        self.assertEqual(page.intake(p, [dict(manual, note="N3")], "Author")["written"], ["N3"])
        self.assertNotIn(("heat/N2", "noted"), record.latest(record.read_events(p)))
        self.assertEqual([r["key"] for r in record.raw_events(p) if r["event"] == "noted"].count("heat/N2"), 1)
        self.assertEqual(self.unmodified(p, "repair")["conflicts"], [])

    def test_a_local_writer_must_append_after_a_synced_future_operation(self):
        p = self.paper()
        future = datetime.now(timezone.utc) + timedelta(days=1)
        record.write_op(p, "version", "Other computer",
                        [{"event": "version", "version": "v1", "pdf_sha256": digest(FIRST),
                          "pages": 1, "commit": None}], now=future)
        asset(p, FIRST).parent.mkdir(parents=True, exist_ok=True)
        asset(p, FIRST).write_bytes(FIRST)
        before = record.raw_events(p)
        self.assertFalse(self.unmodified(p, "status")["needs_build"])
        wall = datetime.now(timezone.utc).replace(microsecond=0)
        self.assertEqual(apply.apply(p, [edit()])[0]["change"], "C1")
        after = record.raw_events(p)
        self.assertEqual(after[:-1], before)
        self.assertEqual(after[-1]["event"], "proposed")
        stamp = datetime.strptime(after[-1]["op"].split("-")[1], "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc)
        self.assertGreaterEqual(stamp, future + timedelta(microseconds=1))
        self.assertLessEqual(wall, datetime.fromisoformat(after[-1]["date"]))
        self.assertLessEqual(datetime.fromisoformat(after[-1]["date"]), datetime.now(timezone.utc))
        self.assertTrue(self.unmodified(p, "status")["needs_build"])
        self.assertEqual(build(p, SECOND)["version"], "v2")
        self.assertEqual(record.raw_events(p)[:-1], after)
        self.assertFalse(self.unmodified(p, "status")["needs_build"])
        decide.decide(p, [choice()], "Author")
        self.assertEqual(record.raw_events(p)[-1]["event"], "decided")
        self.assertTrue(self.unmodified(p, "status")["needs_build"])

    def test_same_note_on_different_pdfs_cannot_transfer_an_answer_in_a_preview_or_a_later_join(self):
        p = self.joined()
        note = noted(2, text="Specify the last symbol.", version="v2")
        note.update(quote="Delta", context_before=None, context_after=None)
        note.pop("event")
        for copy in (self.north, self.south):
            self.assertEqual(page.intake(copy, [note], "Author")["written"], ["N2"])
            append_files(p, copy)
        self.north_ops = {e["op"] for e in record.raw_events(self.north)}
        active = record.latest(record.read_events(self.north))["heat/N2", "noted"]
        losing = record.latest(record.read_events(self.south))["heat/N2", "noted"]
        self.assertEqual(record.note_differences(active, losing), [])
        self.assertEqual((active["basis"], losing["basis"]), (digest(SECOND), digest(THIRD)))
        self.assertNotEqual(record.note_identity(active), record.note_identity(losing))
        self.assertEqual(apply.apply(self.south, [edit("Delta", "Southern", note="N2")])[0]["change"], "C3")
        stale = record.raw_events(self.south)[-1]
        self.assertEqual(stale["basis"], record.note_identity(losing))

        def join_late(q):
            append_files(q, self.south)
            path = q / "main.tex"
            self.assertIn(b"Delta.", path.read_bytes())
            path.write_bytes(path.read_bytes().replace(b"Delta.", rb"\chg{C3}{Delta}{Southern}."))

        earlier = shutil.copytree(p, self.root / "earlier")
        join_late(earlier)
        report = self.unmodified(earlier, "repair")
        plan = self.select(report)
        self.assertIn(identity(active), plan["keep"])
        self.assertIn(identity(losing), plan["aside"])
        plan["aside"].remove(identity(stale))
        plan["keep"].append(identity(stale))
        self.unmodified(earlier, "repair", "--choices", self.file(plan), refused=True)
        selected = self.select(report)
        preview = self.unmodified(earlier, "repair", "--choices", self.file(selected))
        self.assertIn("+Delta.", preview["diff"])

        plan, token = self.preview(p)
        self.assertEqual(self.approve(p, plan, token)["written"], 1)
        matched = shutil.copytree(p, self.root / "matched")
        original = (p / "main.tex").read_bytes()
        join_late(p)
        history = record.raw_events(p)
        report = self.blocked_join(p)
        self.assertEqual({row["id"] for row in report["rows"]}, {identity(active), identity(stale)})
        allowed = {"snapshot": report["snapshot"], "keep": [identity(active)], "aside": [identity(stale)]}
        preview = self.unmodified(p, "repair", "--choices", self.file(allowed))
        self.assertEqual(self.approve(p, allowed, preview["approval"])["written"], 1)
        self.assertEqual((p / "main.tex").read_bytes(), original)
        self.assertEqual(record.raw_events(p)[:-1], history)
        self.assertEqual([row["key"] for row in record.export(p)], ["heat/C1", "heat/C2"])

        apply.apply(self.north, [edit("Delta", "Northern", note="N2")])
        append_files(matched, self.north)
        (matched / "main.tex").write_bytes((self.north / "main.tex").read_bytes())
        self.assertEqual(self.unmodified(matched, "repair")["rows"], [])
        row = record.export(matched)[2]
        self.assertEqual(row["proposed"]["basis"], record.note_identity(active))
        self.assertEqual((row["proposed"]["after_plain"], row["noted"]["basis"]), ("Northern", digest(SECOND)))

    def test_an_answer_to_a_historical_note_keeps_its_pdf_identity_across_replies_and_corrections(self):
        p = self.paper()
        build(p, FIRST)
        doc = noted(1)
        doc["quote"] = "Alpha"
        record.write_op(p, "intake", "Historical", [doc])
        earlier = record.latest(record.read_events(p))
        note = earlier["heat/N1", "noted"]
        self.assertNotIn("basis", note)
        fingerprint = record.note_identity(note, earlier)
        self.assertEqual(fingerprint, record.note_identity(dict(note, basis=digest(FIRST))))
        apply.apply(p, [edit(note="N1")])
        self.assertEqual(record.export(p)[0]["proposed"]["basis"], fingerprint)
        bare = {k: v for k, v in doc.items() if k != "event"}
        self.assertEqual(page.intake(p, [bare], "Author", {"N1": "Shortened."})["written"], ["N1"])
        reply = record.export(p)[0]["noted"]
        self.assertEqual((reply["basis"], record.note_identity(reply)), (digest(FIRST), fingerprint))
        record.write_op(p, "fix", "Historical", [dict(doc, corrects=reply["op"], reply="Changed wording.")])
        corrected = record.export(p)[0]
        self.assertEqual(corrected["noted"]["reply"], "Changed wording.")
        self.assertEqual(record.note_identity(corrected["noted"], record.latest(record.read_events(p))),
                         corrected["proposed"]["basis"])
        self.assertEqual(self.unmodified(p, "repair")["rows"], [])
        before = snapshot(p)
        with self.assertRaises(UsageError):
            page.intake(p, [bare], "Author", {"N1": "Confirmed."})
        self.assertEqual(snapshot(p), before)
        self.assertEqual(record.export(p)[0], corrected)
        self.assertEqual(record.note_identity(corrected["noted"], record.latest(record.read_events(p))),
                         record.note_identity(dict(doc, basis=digest(FIRST))))

    def test_a_supersession_cannot_point_to_an_unrelated_replacement_with_the_same_number(self):
        p = self.paper()
        source = p / "main.tex"
        source.write_bytes(source.read_bytes().replace(TAIL.encode(), b".\nDelta."))
        apply.apply(p, [edit("Alpha", "First")])
        build(p)
        other = shutil.copytree(p, self.root / "other")
        apply.apply(p, [edit("Delta", "Unrelated")])
        apply.apply(other, [edit(None, "Revised", replaces="C1")])
        append_files(p, other)
        merged = source.read_bytes().replace(rb"\chg{C1}{Alpha}{First}", rb"\chg{C2}{Alpha}{Revised}")
        self.assertEqual(merged.count(rb"\chg{C2}"), 2)
        source.write_bytes(merged)
        history = record.raw_events(p)
        report = self.blocked_join(p)
        self.assertEqual(len(report["rows"]), 4)
        revised, = [e for e in history if e.get("after_plain") == "Revised"]
        unrelated, = [e for e in history if e.get("after_plain") == "Unrelated"]
        decision, = [e for e in history if e["event"] == "decided"]
        self.assertEqual((decision["op"], decision["replaced_by"]), (revised["op"], "C2"))
        self.assertNotEqual(unrelated["op"], revised["op"])
        with self.assertRaises(UsageError):
            record.latest([e for e in history if e != revised])
        self.assertFalse(record.conflicts([e for e in history if e != unrelated]))

        def discard(row):
            return {"snapshot": report["snapshot"], "aside": [identity(row)],
                    "keep": [r["id"] for r in report["rows"] if r["event"] != row]}

        self.unmodified(p, "repair", "--choices", self.file(discard(revised)), refused=True)
        plan = discard(unrelated)
        preview = self.unmodified(p, "repair", "--choices", self.file(plan))
        self.assertEqual(self.approve(p, plan, preview["approval"])["written"], 1)
        self.assertEqual(source.read_bytes(), (other / "main.tex").read_bytes())
        self.assertEqual(record.raw_events(p)[:-1], history)
        old, new = record.export(p)
        self.assertEqual((old["state"], new["proposed"]["after_plain"]), ("superseded", "Revised"))
        self.assertEqual(old["decided"]["op"], new["proposed"]["op"])
        self.assertEqual(decide.check(p), {"pending": ["C2"], "problems": []})
        for key, kind, field in (("heat/C2", "proposed", "why"), ("heat/C1", "decided", "note")):
            for text in ("First correction.", "Second correction."):
                prior = record.latest(record.read_events(p))[key, kind]
                fields = {k: v for k, v in prior.items() if k not in ("key", "op", "date", "tool", "by")}
                fields.update(corrects=prior["op"])
                fields[field] = text
                record.write_op(p, "fix", "Author", [fields])
                self.assertEqual(record.latest(record.read_events(p))[key, kind][field], text)
                self.assertEqual(self.unmodified(p, "repair")["rows"], [])
        old, new = record.export(p)
        self.assertNotEqual(old["decided"]["op"], new["proposed"]["op"])
        self.assertEqual(old["decided"]["replaced_by"], new["proposed"]["change"])
        self.assertEqual(decide.check(p), {"pending": ["C2"], "problems": []})


if __name__ == "__main__":
    unittest.main()
