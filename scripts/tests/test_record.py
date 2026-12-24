"""The record core, its writer, its reader and its join."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import run_pt  # noqa: E402
from papertracked import UsageError, __version__, record  # noqa: E402


def make_paper(folder: Path, name: str = "heat", form=2) -> Path:
    (folder / ".papertracked").mkdir(parents=True)
    settings = {"record_format": form, "desk": {"kind": "hosted"}, "paper": name, "main": "main.tex", "build": "latexmk -pdf"}
    (folder / ".papertracked" / "paper.json").write_text(json.dumps(settings), encoding="utf-8")
    return folder


def noted(n, text="cut this sentence", version="v1"):
    return {"event": "noted", "note": f"N{n}", "text": text, "quote": "some words",
            "target": "text", "version": version, "page": 1, "reply": None,
            "context_before": "words before", "context_after": "words after"}


def proposed(c, n=None, before="old words", after="new words", **extra):
    return {"event": "proposed", "change": f"C{c}", "note": f"N{n}" if n else None,
            "target": "text", "on": "original", "origin": "agent", "file": "main.tex",
            "line": 12, "commit": None, "before_tex": before, "before_plain": before,
            "after_tex": after, "after_plain": after, "context_before": "x",
            "context_after": "y", "context_flags": [], "why": "The note asks for it.", **extra}


def decided(c, decision="accepted", via="finalize", text="new words", replaced_by=None, note=None):
    return {"event": "decided", "change": f"C{c}", "decision": decision, "via": via,
            "note": note, "commit": None, "text_as_decided_plain": text,
            "replaced_by": replaced_by}


def at(minute: int) -> datetime:
    return datetime(2026, 12, 17, 10, minute, 0, tzinfo=timezone.utc)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pt-record-"))
        self.paper = make_paper(self.tmp / "paper")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def record_files(self):
        folder = record.record_dir(self.paper)
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


class WriteOp(Case):
    def test_failed_creation_preserves_an_unrelated_preexisting_temporary_file(self):
        final, content = record.make_op(self.paper, "apply", "agent", [proposed(1)])
        final.parent.mkdir(parents=True)
        prior = final.with_name(f".{final.stem}.tmp")
        prior.write_bytes(b"another writer owns this file")
        with self.assertRaises(FileExistsError):
            record.save_op(final, content)
        self.assertEqual(prior.read_bytes(), b"another writer owns this file")
        self.assertFalse(final.exists())
        self.assertEqual(record.read_events(self.paper), [])

    def test_one_file_with_the_common_fields_and_lf_line_ends(self):
        path = record.write_op(self.paper, "round", "agent", [noted(1), proposed(1, 1)])
        self.assertRegex(path.name, record.OP_FILE)
        self.assertNotIn(b"\r", path.read_bytes())
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([e["key"] for e in events], ["heat/N1", "heat/C1"])
        for event in events:
            self.assertEqual(event["op"], path.stem)
            self.assertEqual(event["by"], "agent")
            self.assertEqual(event["tool"], __version__)
            datetime.fromisoformat(event["date"])

    def test_page_event_has_the_id_page(self):
        path = record.write_op(self.paper, "page", "Ada", [{"event": "page", "url": "https://claude.ai/x", "account": "work"}])
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["key"], "heat/page")

    def test_the_writer_refuses_what_the_schema_does_not_allow(self):
        bad = {
            "missing field": {k: v for k, v in proposed(1).items() if k != "why"},
            "unknown field": proposed(1, colour="blue"),
            "value outside enum": decided(1, decision="maybe"),
            "string for integer": {**proposed(1), "line": "12"},
            "boolean for integer": {**noted(1), "page": True},
            "wrong id form": {**proposed(1), "change": "X1"},
            "unknown kind": {"event": "figured", "change": "C1"},
        }
        for label, event in bad.items():
            with self.subTest(label), self.assertRaises(UsageError):
                record.write_op(self.paper, "round", "agent", [noted(1), event])
        self.assertEqual(self.record_files(), [])

    def test_the_writer_refuses_a_bad_operation_kind(self):
        with self.assertRaises(UsageError):
            record.write_op(self.paper, "Round", "agent", [noted(1)])


class ReadOrder(Case):
    def test_files_are_read_in_the_order_of_their_times(self):
        record.write_op(self.paper, "finalize", "Ada", [decided(1, "accepted")], now=at(30))
        record.write_op(self.paper, "finalize", "Ada", [decided(1, "rejected", text="old words")], now=at(10))
        ops = [e["op"] for e in record.read_events(self.paper)]
        self.assertTrue(ops[0].startswith("finalize-20261217T101000"))
        self.assertTrue(ops[1].startswith("finalize-20261217T103000"))
        self.assertEqual([e["decision"] for e in record.read_events(self.paper)], ["rejected", "accepted"])
        with self.assertRaises(UsageError) as ctx:
            record.latest(record.read_events(self.paper))
        for ident in ["C1", *ops]:
            self.assertIn(ident, str(ctx.exception))

    def test_an_explicit_correction_may_reverse_the_earlier_choice(self):
        first = record.write_op(self.paper, "finalize", "Ada", [decided(1, "rejected", text="old words")], now=at(10))
        record.write_op(self.paper, "finalize", "Ada", [dict(decided(1, "accepted"), corrects=first.stem)], now=at(30))
        self.assertEqual(record.latest(record.read_events(self.paper))[("heat/C1", "decided")]["decision"], "accepted")
        self.assertEqual([e["decision"] for e in record.raw_events(self.paper)], ["rejected", "accepted"])

    def test_a_later_line_of_one_file_wins(self):
        record.write_op(self.paper, "round", "agent", [proposed(1, after="first"), proposed(1, after="second")])
        self.assertEqual(record.export(self.paper)[0]["proposed"]["after_plain"], "second")

    def test_a_correction_replaces_the_event_it_corrects(self):
        first = record.write_op(self.paper, "round", "agent", [proposed(1, after="typo")], now=at(1))
        record.write_op(self.paper, "round", "agent", [proposed(1, after="fixed", corrects=first.stem)], now=at(2))
        self.assertEqual(record.export(self.paper)[0]["proposed"]["after_plain"], "fixed")

    def test_readers_ignore_unknown_kinds_and_keep_unknown_fields(self):
        future = record.record_dir(self.paper) / "round-20261217T100000000000Z-abcdef.jsonl"
        future.parent.mkdir(parents=True)
        lines = [{"key": "heat/C1", "event": "figured", "op": future.stem},
                 {**proposed(1), "key": "heat/C1", "op": future.stem, "added_later": 7}]
        future.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        rows = record.export(self.paper)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["proposed"]["added_later"], 7)

    def test_a_temporary_file_is_not_read(self):
        record.write_op(self.paper, "round", "agent", [proposed(1)])
        (record.record_dir(self.paper) / ".round-x.tmp").write_text("not json", encoding="utf-8")
        self.assertEqual(len(record.read_events(self.paper)), 1)

    def test_a_broken_line_is_named_by_file_and_line(self):
        path = record.write_op(self.paper, "round", "agent", [proposed(1)])
        with open(path, "a", encoding="utf-8") as out:
            out.write("{broken\n")
        with self.assertRaisesRegex(UsageError, f"{path.name} line 2"):
            record.read_events(self.paper)

    def test_a_record_file_with_another_name_form_is_refused(self):
        record.record_dir(self.paper).mkdir(parents=True)
        (record.record_dir(self.paper) / "R1.jsonl").write_text("", encoding="utf-8")
        with self.assertRaisesRegex(UsageError, "name form"):
            record.read_events(self.paper)

    def test_a_newer_record_format_is_refused(self):
        newer = make_paper(self.tmp / "newer", form=3)
        with self.assertRaisesRegex(UsageError, r"record_format 3\..*Update PaperTracked\."):
            record.read_events(newer)

    def test_a_folder_without_settings_is_refused(self):
        with self.assertRaisesRegex(UsageError, "setup skill"):
            record.read_events(self.tmp)


class Export(Case):
    def test_one_joined_object_per_change_in_number_order(self):
        record.write_op(self.paper, "round", "agent",
                        [noted(1), proposed(1, 1), proposed(2), proposed(10)], now=at(1))
        record.write_op(self.paper, "finalize", "Ada",
                        [decided(1), decided(2, "superseded", text=None, replaced_by="C10")], now=at(2))
        rows = record.export(self.paper)
        self.assertEqual([r["key"] for r in rows], ["heat/C1", "heat/C2", "heat/C10"])
        self.assertEqual([r["state"] for r in rows], ["accepted", "superseded", "undecided"])
        self.assertEqual(rows[0]["noted"]["text"], "cut this sentence")
        self.assertIsNone(rows[1]["noted"])
        self.assertEqual(rows[1]["decided"]["replaced_by"], "C10")


GIT_ENV = {"GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
           "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
           "GIT_CONFIG_NOSYSTEM": "1"}


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class TwoClones(Case):
    """Two clones append different operations, and the export is identical on both."""

    def git(self, folder: Path, *argv):
        empty = self.tmp / "empty.gitconfig"
        empty.touch()
        env = {**os.environ, **GIT_ENV, "GIT_CONFIG_GLOBAL": str(empty)}
        result = subprocess.run(["git", "-C", str(folder), *argv], capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)

    def export_bytes(self, paper: Path) -> bytes:
        result = run_pt("export", "--paper", str(paper), binary=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        return result.stdout

    def test_two_clones_export_the_same_record(self):
        origin = self.paper
        (origin / "main.tex").write_text("\\documentclass{article}\n", encoding="utf-8")
        record.write_op(origin, "round", "agent", [noted(1), proposed(1, 1), proposed(2)], now=at(1))
        self.git(origin, "init", "-q")
        self.git(origin, "add", "-A")
        self.git(origin, "commit", "-q", "-m", "first round")
        a, b = self.tmp / "a", self.tmp / "b"
        self.git(self.tmp, "clone", "-q", str(origin), str(a))
        self.git(self.tmp, "clone", "-q", str(origin), str(b))

        record.write_op(a, "finalize", "Ada", [decided(1, note="accept everything", via="chat")], now=at(5))
        self.git(a, "add", "-A")
        self.git(a, "commit", "-q", "-m", "finalize on a")
        record.write_op(b, "round", "agent", [noted(2, version="v2"), proposed(3, 2),
                                              {"event": "excluded", "change": "C2", "exclude": True, "why": "a test"}],
                        now=at(4))
        self.git(b, "add", "-A")
        self.git(b, "commit", "-q", "-m", "round on b")
        self.assertNotEqual(self.export_bytes(a), self.export_bytes(b))

        self.git(a, "pull", "-q", "--no-rebase", "--no-edit", str(b), "HEAD")
        self.git(b, "pull", "-q", "--no-rebase", "--no-edit", str(a), "HEAD")
        self.assertEqual(sorted(os.listdir(record.record_dir(a))), sorted(os.listdir(record.record_dir(b))))
        exported = self.export_bytes(a)
        self.assertEqual(exported, self.export_bytes(b))
        rows = [json.loads(line) for line in exported.decode("utf-8").splitlines()]
        self.assertEqual([(r["key"], r["state"]) for r in rows],
                         [("heat/C1", "accepted"), ("heat/C2", "undecided"), ("heat/C3", "undecided")])
        self.assertTrue(rows[1]["excluded"]["exclude"])
        self.assertEqual(rows[0]["decided"]["note"], "accept everything")


if __name__ == "__main__":
    unittest.main()
