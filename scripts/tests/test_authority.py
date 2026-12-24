"""One paper, one authority, and a verified copy of each available historical PDF."""
import json
import os
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TESTS, link_directory, run_pt, snapshot  # noqa: E402
from papertracked import UsageError, apply, decide, local, macros, page, record, setup, storage, version  # noqa: E402
from test_desk import annotation  # noqa: E402
from test_integrity import TEXT, choice, edit  # noqa: E402
from test_record import at, noted  # noqa: E402

URL = "https://example.invalid/review/one"
OLD_COMMIT = "b" * 40
FIRST = b"%PDF-1.5 first\n"
SECOND = b"%PDF-1.5 second\n"
THIRD = b"%PDF-1.5 third\n"
PREVIOUS = (TESTS / "fixtures/tracked-v0.1.3.sty").read_bytes()


def digest(data):
    return sha256(data).hexdigest()


def asset(paper, data):
    return paper / ".papertracked/pdfs" / (digest(data) + ".pdf")


def historical(paper, *pdfs):
    for n, data in enumerate(pdfs, 1):
        record.write_op(paper, "version", "agent",
                        [{"event": "version", "version": f"v{n}", "commit": OLD_COMMIT,
                          "pdf_sha256": digest(data), "pages": 1}], now=at(n))


def outputs(paper, data=FIRST):
    stem = paper / record.paper_settings(paper)["main"]
    stem.with_suffix(".pdf").write_bytes(data)
    stem.with_suffix(".log").write_bytes(b"Output written on main.pdf (1 page, 1200 bytes).\n")


def rewind(paper):
    """Retain the real history but restore the previous format's settings and ignore rules."""
    folder = paper / ".papertracked"
    settings = dict(record.paper_settings(paper), record_format=1, custom={"label": "Keep me", "show": False})
    rules = b"work/\r\npage.html\r\n"
    if settings["desk"]["kind"] == "hosted":
        del settings["desk"]
    else:
        rules += b"desk/\r\n"
    (folder / "paper.json").write_bytes(json.dumps(settings).encode())
    (folder / ".gitignore").write_bytes(rules + b"# Other rules\r\nmy-private-file")
    return settings


class AuthorityCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pt-authority-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def paper(self, name="paper", kind="hosted", main="main.tex"):
        paper = self.root / name
        source = paper / main
        source.parent.mkdir(parents=True)
        source.write_bytes(TEXT.encode())
        setup.setup(paper, "heat", main, "pdflatex main.tex", True, desk=kind)
        with local.exclusive(paper, "record"):
            pass
        return paper

    def cli(self, paper, *args, host="codex", refused=False):
        result = run_pt("--require-api", "2", "--host", host, *args, "--paper", str(paper))
        self.assertEqual(result.returncode, 2 if refused else 0, (args, result.stderr, result.stdout))
        if refused:
            self.assertEqual(result.stdout, "")
            self.assertNotIn("Traceback", result.stderr)
            self.assertTrue(result.stderr.strip())
            return result.stderr
        return json.loads(result.stdout)

    def unmodified(self, paper, *args, **kwargs):
        before = snapshot(paper)
        result = self.cli(paper, *args, **kwargs)
        self.assertEqual(snapshot(paper), before)
        return result


class Routing(AuthorityCase):
    def test_setup_uses_the_authors_choice_even_when_another_client_calls_it(self):
        for host, requested in (("claude", None), ("codex", None), ("codex", "hosted"), ("claude", "hosted")):
            with self.subTest(host=host, desk=requested):
                p = self.root / (host + str(requested))
                p.mkdir()
                (p / "main.tex").write_bytes(TEXT.encode())
                args = ["setup", "--name", "heat", "--main", "main.tex", "--build", "pdflatex main.tex",
                        "--commit-rounds", "no"]
                if requested:
                    args += ["--desk", requested]
                self.cli(p, *args, host=host)
                obj = record.paper_settings(p)
                kind = requested or "local"
                self.assertEqual((obj["record_format"], obj["desk"]["kind"]), (2, kind))
                if kind == "local":
                    self.assertRegex(obj["desk"]["id"], r"^[0-9a-f]{32}$")
                else:
                    self.assertEqual(obj["desk"], {"kind": "hosted"})
                self.assertFalse((p / ".papertracked/page.html").exists())
                self.assertEqual((p / ".papertracked/.gitignore").read_bytes().splitlines().count(b"/pdfs/"), 1)
                for other in ("codex", "claude"):
                    self.assertEqual(self.unmodified(p, "status", host=other)["desk"], obj["desk"])
                    disallowed = [("desk",), ("inbox",), ("wait",)] if kind == "hosted" else [
                        ("page", "--stage"), ("seed",), ("drain", "--events", "absent", "--by", "Author"),
                        ("fold", "--events", "absent")]
                    for command in disallowed:
                        error = self.unmodified(p, *command, refused=True, host=other)
                        self.assertIn(kind, error.lower())
                outputs(p)
                self.assertEqual(self.cli(p, "version", "--exit-code", "0", host="claude")["version"], "v1")
                self.assertEqual(self.cli(p, "version", "--exit-code", "0", host="codex")["version"], "v1")
                if kind == "hosted":
                    self.cli(p, "page", "--stage", host="codex")
                    self.assertEqual((p / ".papertracked/page.html").read_bytes(), page.render("hosted").encode())
                    self.unmodified(p, "seed", host="codex")
                else:
                    self.assertEqual(self.unmodified(p, "inbox", host="claude")["notes"], 0)
                self.assertEqual(record.paper_settings(p), obj)

    def test_library_default_and_cli_default_are_local_and_api_one_cannot_touch_a_paper(self):
        p = self.root / "default"
        p.mkdir()
        (p / "main.tex").write_bytes(TEXT.encode())
        setup.setup(p, "heat", "main.tex", "latexmk -pdf", False)
        self.assertEqual(record.paper_settings(p)["desk"]["kind"], "local")
        for path in (p, self.root / "absent"):
            before = snapshot(self.root)
            blocked = run_pt("--require-api", "1", "--host", "claude", "prepare", "--paper", path)
            self.assertEqual(blocked.returncode, 2)
            self.assertIn("API 2", blocked.stderr)
            self.assertIn("API 1", blocked.stderr)
            self.assertEqual(snapshot(self.root), before)

    def test_malformed_or_inconsistent_desk_settings_are_not_a_new_authority(self):
        p = self.paper()
        target = p / ".papertracked/paper.json"
        original = record.paper_settings(p)
        for change in ({"desk": None}, {"desk": {"kind": "other"}}, {"desk": {"kind": "local"}},
                       {"desk": {"kind": "local", "id": "bad"}}, {"record_format": True},
                       {"record_format": "1"}, {"record_format": 3}, {}):
            with self.subTest(change=change):
                data = dict(original, **change)
                if not change:
                    del data["desk"]
                target.write_bytes(json.dumps(data).encode())
                self.unmodified(p, "prepare", refused=True)
        target.write_bytes(json.dumps(original).encode())
        page.stage(p)
        page.address(p, URL, "Original")
        target.write_bytes(json.dumps(dict(original, desk={"kind": "local", "id": "a"*32})).encode())
        self.assertIn("hosted", self.unmodified(p, "prepare", refused=True))
        other = self.paper("local", "local")
        identity = record.paper_settings(other)["desk"]["id"]
        history = annotation(1)
        historical(other, FIRST)
        page.drain(other, {history["id"]: history["data"]}, "local/" + identity)
        for desk in ({"kind": "hosted"}, {"kind": "local", "id": "e" * 32}):
            (other / ".papertracked/paper.json").write_bytes(json.dumps(dict(original, desk=desk)).encode())
            self.assertIn("desk", self.unmodified(other, "prepare", refused=True))

    def test_stale_staged_html_cannot_be_recorded_as_this_release(self):
        p = self.paper()
        path = page.stage(p)
        path.write_bytes(path.read_bytes() + b"<!-- replaced by another engine -->")
        self.unmodified(p, "page", "--url", URL, "--account", "Original", refused=True)
        self.assertIsNone(page.address(p))
        self.cli(p, "page", "--stage")
        saved = self.cli(p, "page", "--url", URL, "--account", "Original")
        self.assertEqual((saved["file"], saved["url"]), (digest(page.render("hosted").encode()), URL))

    def test_both_writers_share_a_neutral_lock_even_before_migration(self):
        for kind in ("hosted", "local"):
            p = self.paper(kind, kind)
            rewind(p)
            before = snapshot(p)
            with local.exclusive(p, "record"):
                self.assertTrue((p / ".papertracked/work/record.lock").is_file())
                self.assertFalse((p / ".papertracked/desk/record.lock").exists())
                error = self.cli(p, "prepare", host="claude", refused=True)
                self.assertIn("updating", error)
                self.assertEqual(self.cli(p, "status")["record_format"], 1)
            self.assertEqual(snapshot(p), before)
            self.assertEqual(self.cli(p, "prepare")["desk"]["kind"], kind)

    def test_a_redirected_lock_cannot_dirty_a_legacy_paper_or_another_folder(self):
        p = self.paper()
        rewind(p)
        work = p / ".papertracked/work"
        outside = self.root / "outside"
        work.rename(outside)
        link_directory(work, outside)
        before = snapshot(outside)
        self.unmodified(p, "prepare", refused=True)
        self.assertEqual(snapshot(outside), before)
        self.assertEqual(record.paper_settings(p)["record_format"], 1)


class Migration(AuthorityCase):
    def test_legacy_reads_are_inert_and_preserve_owned_and_deferred_pages_and_unfinished_work(self):
        for kind in ("local", "deferred", "published"):
            with self.subTest(kind=kind):
                p = self.paper(kind, "local" if kind == "local" else "hosted")
                historical(p, FIRST)
                outputs(p)
                if kind == "published":
                    page.stage(p)
                    page.address(p, URL, "Existing")
                desk = record.paper_settings(p)["desk"]
                act = annotation(1)
                events = {act["id"]: act["data"]}
                if kind != "deferred":
                    page.drain(p, events, "Existing" if kind == "published" else "local/" + desk["id"])
                apply.apply(p, [edit()])
                previous = rewind(p)
                folder = p / ".papertracked"
                (folder / "work/record.lock").unlink()
                (folder / "work").rmdir()
                before = snapshot(p)
                records = snapshot(folder / "record")
                status = self.unmodified(p, "status", host="claude")
                self.assertEqual((status["record_format"], status["desk"], status["needs_build"]), (1, desk, True))
                if kind != "local":
                    address = self.unmodified(p, "page")
                    if kind == "published":
                        self.assertEqual((address["account"], address["url"]), ("Existing", URL))
                    else:
                        self.assertIsNone(address)
                self.assertEqual(self.unmodified(p, "check")["pending"], ["C1"])
                self.assertEqual(snapshot(p), before)
                self.assertEqual(self.cli(p, "prepare"),
                                 {"record_format": 2, "desk": desk, "preserved": ["v1"], "missing": []})
                self.assertEqual(record.paper_settings(p), dict(previous, record_format=2, desk=desk))
                self.assertEqual(snapshot(folder / "record"), records)
                self.assertEqual(asset(p, FIRST).read_bytes(), FIRST)
                if kind != "deferred":
                    self.assertEqual(record.author_events(record.read_events(p)), events)
                if kind == "published":
                    self.assertEqual(self.unmodified(p, "page"), address)
                self.assertEqual(self.unmodified(p, "check")["pending"], ["C1"])
                rules = (folder / ".gitignore").read_bytes()
                self.assertIn(b"# Other rules\r\nmy-private-file\r\n/pdfs/\r\n", rules)
                self.assertEqual(rules.splitlines().count(b"/pdfs/"), 1)
                self.assertEqual(self.unmodified(p, "prepare")["preserved"], ["v1"])

    def test_the_first_validated_write_protects_a_legacy_main_pdf(self):
        for operation in ("apply", "decide", "version", "intake", "drain", "upgrade", "stage"):
            with self.subTest(operation=operation):
                p = self.paper(operation)
                historical(p, FIRST)
                if operation == "decide":
                    apply.apply(p, [edit()])
                if operation == "upgrade":
                    (p / "tracked.sty").write_bytes(PREVIOUS)
                outputs(p)
                previous = rewind(p)
                old = snapshot(record.record_dir(p))
                if operation == "apply":
                    apply.apply(p, [edit()])
                elif operation == "decide":
                    decide.decide(p, [choice()], "Author")
                elif operation == "version":
                    self.assertEqual(version.version(p, exit_code=0)["version"], "v1")
                    self.assertEqual(snapshot(record.record_dir(p)), old)
                elif operation == "intake":
                    note = noted(1)
                    del note["event"]
                    page.intake(p, [note], "Author")
                elif operation == "drain":
                    item = annotation(1)
                    page.drain(p, {item["id"]: item["data"]}, "Author")
                elif operation == "upgrade":
                    macros.Macros(p).begin(digest(PREVIOUS))
                    self.assertEqual(macros.Macros(p).status()["macros"], "pending")
                else:
                    page.stage(p)
                self.assertEqual(record.paper_settings(p), dict(previous, record_format=2, desk={"kind": "hosted"}))
                self.assertEqual(asset(p, FIRST).read_bytes(), FIRST)
                self.assertTrue(old.items() <= snapshot(record.record_dir(p)).items())
                self.assertEqual(record.read_events(p)[0]["commit"], OLD_COMMIT)

    def test_failed_validation_does_not_migrate_or_publish_work(self):
        p = self.paper()
        historical(p, FIRST)
        outputs(p)
        rewind(p)
        self.unmodified(p, "version", "--exit-code", "1", refused=True)
        self.unmodified(p, "page", "--url", URL, "--account", "Author", refused=True)
        before = snapshot(p)
        with self.assertRaises(UsageError):
            apply.apply(p, [edit("absent", "new")])
        with self.assertRaises(UsageError):
            decide.decide(p, [choice()], "Author")
        with self.assertRaises(UsageError):
            page.intake(p, [{"note": "N1"}], "Author")
        self.assertEqual(snapshot(p), before)

    def test_preserving_a_pending_macro_recovery_and_cancelling_it(self):
        p = self.paper()
        historical(p, FIRST)
        outputs(p)
        (p / "tracked.sty").write_bytes(PREVIOUS)
        macros.Macros(p).begin(digest(PREVIOUS))
        rewind(p)
        backup = macros.Macros(p).backup
        saved = backup.read_bytes()
        self.assertEqual(self.unmodified(p, "status")["macros"], "pending")
        self.cli(p, "prepare")
        self.assertEqual(backup.read_bytes(), saved)
        self.assertEqual(self.cli(p, "cancel-upgrade")["macros"], "legacy")
        self.assertEqual((p / "tracked.sty").read_bytes(), PREVIOUS)
        self.assertFalse(backup.exists())
        self.assertEqual(asset(p, FIRST).read_bytes(), FIRST)

    def test_interrupt_after_copy_but_before_publishing_settings_is_resumable(self):
        p = self.paper()
        historical(p, FIRST)
        outputs(p)
        settings = rewind(p)
        before = snapshot(record.record_dir(p))
        original = (p / "main.tex").read_bytes()
        write = storage.write_file

        def interrupt(path, *args, **kwargs):
            if path.name == "paper.json":
                self.assertEqual(asset(p, FIRST).read_bytes(), FIRST)
                self.assertIn(b"/pdfs/", (p / ".papertracked/.gitignore").read_bytes().splitlines())
                raise OSError("Interrupted before settings")
            return write(path, *args, **kwargs)

        with patch.object(storage, "write_file", interrupt), self.assertRaisesRegex(OSError, "Interrupted"):
            apply.apply(p, [edit()])
        self.assertEqual(record.paper_settings(p), settings)
        self.assertEqual(snapshot(record.record_dir(p)), before)
        self.assertEqual((p / "main.tex").read_bytes(), original)
        apply.apply(p, [edit()])
        self.assertEqual(decide.check(p)["pending"], ["C1"])
        self.assertEqual(record.paper_settings(p)["record_format"], 2)
        self.assertEqual((p / ".papertracked/.gitignore").read_bytes().splitlines().count(b"/pdfs/"), 1)


class Assets(AuthorityCase):
    def test_a_local_legacy_store_and_a_nested_main_are_both_protected_in_version_order(self):
        p = self.paper(kind="local", main="source/main.tex")
        data = [FIRST, SECOND, THIRD] + [FIRST] * 7
        historical(p, *data)
        outputs(p, SECOND)
        old = p / ".papertracked/desk/pdfs" / asset(p, FIRST).name
        old.parent.mkdir(parents=True)
        old.write_bytes(FIRST)
        identity = rewind(p)["desk"]
        previous = snapshot(old.parent)
        self.assertEqual(self.cli(p, "prepare"), {"record_format": 2, "desk": identity,
                         "preserved": ["v1", "v2"] + [f"v{i}" for i in range(4, 11)], "missing": ["v3"]})
        self.assertEqual(snapshot(old.parent), previous)
        self.assertEqual({path.read_bytes() for path in asset(p, FIRST).parent.iterdir()}, {FIRST, SECOND})
        viewer = local.PaperDesk(p)
        self.assertEqual((viewer.pdf("v1"), viewer.pdf("v2"), viewer.pdf("v10")), (FIRST, SECOND, FIRST))
        with self.assertRaises(UsageError):
            viewer.pdf("v3")
        outputs(p, THIRD)
        self.assertEqual(self.cli(p, "prepare")["missing"], [])
        self.assertEqual(viewer.pdf("v3"), THIRD)
        outputs(p, b"%PDF-1.6 rebuilt")
        self.assertEqual(version.version(p, exit_code=0)["version"], "v11")
        self.assertEqual([viewer.pdf(f"v{i}") for i in range(1, 11)], data)
        self.assertEqual(record.paper_settings(p)["desk"], identity)

    def test_hosted_seed_never_offers_an_unrelated_main_or_mismatched_published_pdf(self):
        p = self.paper()
        historical(p, FIRST, SECOND)
        outputs(p, THIRD)
        rewind(p)
        self.assertEqual(self.cli(p, "prepare")["missing"], ["v1", "v2"])
        self.assertFalse(asset(p, THIRD).exists())
        self.assertEqual([item["on_disk"] for item in page.seed(p)["pdfs"]], [False, False])
        storage.keep_pdf(p, digest(FIRST), FIRST)
        version.version(p, exit_code=0)
        pdfs = self.unmodified(p, "seed")["pdfs"]
        self.assertEqual([row["on_disk"] for row in pdfs], [True, False, True])
        for row, data in zip(pdfs, (FIRST, SECOND, THIRD)):
            self.assertEqual((row["sha256"], p / row["file"]), (digest(data), asset(p, data)))
        for mismatch in ({"asset": "old.pdf", "pdf_sha256": digest(SECOND)}, {"asset": "unknown.pdf"},
                         {"pdf_sha256": digest(SECOND)}):
            with self.subTest(mismatch=mismatch), self.assertRaises(UsageError):
                page.seed(p, {"versions": [{"id": "v1", "data": mismatch, "version": 1}]})
        kept = {"versions": [{"id": "v1", "data": {"asset": "one.pdf", "pdf_sha256": digest(FIRST)}, "version": 1}]}
        self.assertEqual([row["version"] for row in page.seed(p, kept)["pdfs"]], ["v2", "v3"])

    def test_a_failed_copy_or_record_save_cannot_publish_a_false_version(self):
        for kind in ("local", "hosted"):
            p = self.paper(kind, kind)
            outputs(p)
            with patch.object(storage, "write_file", side_effect=OSError("No space")), self.assertRaises(OSError):
                version.version(p, exit_code=0)
            self.assertEqual(record.read_events(p), [])
            self.assertFalse(asset(p, FIRST).exists())
            with patch.object(record, "save_op", side_effect=OSError("No space")), self.assertRaises(OSError):
                version.version(p, exit_code=0)
            self.assertEqual(record.read_events(p), [])
            self.assertEqual(asset(p, FIRST).read_bytes(), FIRST)
            saved = snapshot(asset(p, FIRST).parent)
            self.assertEqual(version.version(p, exit_code=0)["version"], "v1")
            self.assertEqual(snapshot(asset(p, FIRST).parent), saved)
            self.assertEqual(len(record.read_events(p)), 1)
            self.assertIsNone(record.read_events(p)[0]["commit"])
            asset(p, FIRST).write_bytes(SECOND)
            self.unmodified(p, "version", "--exit-code", "0", refused=True)
            self.unmodified(p, "prepare", refused=True)
            self.assertEqual(asset(p, FIRST).read_bytes(), SECOND)
            self.assertEqual(len(record.read_events(p)), 1)

    def test_bad_digests_linked_files_and_damaged_legacy_bytes_are_never_rebound(self):
        p = self.paper(kind="local")
        historical(p, FIRST)
        old = p / ".papertracked/desk/pdfs" / asset(p, FIRST).name
        old.parent.mkdir(parents=True)
        old.write_bytes(SECOND)
        rewind(p)
        prior = snapshot(old.parent)
        self.cli(p, "prepare", refused=True)
        self.assertEqual(snapshot(old.parent), prior)
        self.assertEqual(record.paper_settings(p)["record_format"], 1)
        self.assertFalse(asset(p, FIRST).exists())
        old.write_bytes(FIRST)
        self.cli(p, "prepare")
        for name in (None, "../paper", "0" * 63, "A" * 64, digest(SECOND)):
            with self.subTest(name=name), self.assertRaises(UsageError):
                storage.keep_pdf(p, name, FIRST)
        self.assertFalse(asset(p, SECOND).exists())
        outside = self.root / "another.pdf"
        os.link(asset(p, FIRST), outside)
        self.unmodified(p, "prepare", refused=True)
        self.assertEqual(outside.read_bytes(), FIRST)

    def test_the_verified_file_cannot_be_redirected_outside_the_paper(self):
        p = self.paper()
        outside = self.root / "elsewhere"
        outside.mkdir()
        link_directory(p / ".papertracked/pdfs", outside)
        outputs(p)
        self.unmodified(p, "version", "--exit-code", "0", refused=True)
        self.assertEqual(snapshot(outside), {})
        self.assertEqual(record.read_events(p), [])


if __name__ == "__main__":
    unittest.main()
