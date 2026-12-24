"""Only the author's exact approved file may be replaced, with a recoverable rebuild."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import EXAMPLE, PACKAGE, ROUND1, PaperCase, link_directory, snapshot  # noqa: E402
from papertracked import UsageError, apply, decide, macros, page, record, setup, version  # noqa: E402

# Verbatim release files. 0.1.1 and 0.1.2 shipped identical bytes. No checkout history required.
FIXTURES = Path(__file__).resolve().parent / "fixtures"
FIRST = (FIXTURES / "tracked-v0.1.0.sty").read_bytes()
OLD = (FIXTURES / "tracked-v0.1.2.sty").read_bytes()
PREVIOUS = (FIXTURES / "tracked-v0.1.3.sty").read_bytes()
HISTORICAL = (FIRST, OLD, PREVIOUS)
CURRENT = (PACKAGE / "tex" / "tracked.sty").read_bytes()
CUSTOM = OLD + b"% A local customization.\n"


def digest(data):
    return hashlib.sha256(data).hexdigest()


class UpgradeCase(PaperCase):
    def begin(self, data=OLD):
        self.style.write_bytes(data)
        old = self.status()
        self.assertEqual((old["macros"], old["sha256"]), ("legacy", digest(data)))
        self.pt("upgrade-macros", "--from-sha256", old["sha256"])
        self.assertEqual(self.style.read_bytes(), CURRENT)
        self.assertEqual(self.status()["macros"], "pending")

    def finish(self, code=0, refused=False):
        return self.pt("finish-upgrade", "--exit-code", str(code), refused=refused)


class Consent(UpgradeCase):
    def test_every_retired_digest_has_the_exact_reviewed_release_fixture(self):
        expected = {
            "tracked-v0.1.0.sty": "775ad16a1f174cc9d9bec64343e5480cec9069733272d9d9fa6780fd59dc80e7",
            "tracked-v0.1.2.sty": "30097213282347003223289415db54e6942b21935164f3196906adc0373223a1",
            "tracked-v0.1.3.sty": "8c4850b4aa772f5c58da0dec14797fb9c0075ad6a01dda6e4c6c7f85664c2467",
        }
        self.assertEqual({p.name: digest(p.read_bytes()) for p in FIXTURES.glob("tracked-*.sty")}, expected)
        self.assertEqual(set(macros.LEGACY), set(expected.values()))
        self.assertNotIn(digest(CURRENT), expected.values())
        self.assertEqual(digest(CURRENT), "aa721923e338f99b97845286df515e1c6b3076c46e15a1b621581e4f1cfe02ca")

    def test_each_distributed_file_upgrades_once_and_writes_no_version(self):
        for data in HISTORICAL:
            with self.subTest(sha=digest(data)):
                self.begin(data)
                self.build_output()
                self.finish()
                state = self.status()
                self.assertEqual((state["macros"], state["sha256"]), ("current", digest(CURRENT)))
                self.assertEqual(record.read_events(self.paper), [])
                self.assertTrue(state["needs_build"])
                before = snapshot(self.paper)
                self.pt("upgrade-macros", "--from-sha256", state["sha256"])
                self.assertEqual(snapshot(self.paper), before)

    def test_missing_custom_and_non_checkout_line_endings_are_never_replaced(self):
        self.style.unlink()
        for data in (None, CUSTOM, OLD.replace(b"\n", b"\r"), OLD.replace(b"\n", b"\r\r\n"),
                     CURRENT.replace(b"\n", b" \r\n", 1), b""):
            with self.subTest(size=None if data is None else len(data)):
                if data is not None:
                    self.style.write_bytes(data)
                before = snapshot(self.paper)
                state = self.status()
                expected = ("missing", None) if data is None else ("unknown", digest(data))
                self.assertEqual((state["macros"], state["sha256"]), expected)
                self.pt("upgrade-macros", "--from-sha256", state["sha256"] or digest(OLD), refused=True)
                self.assertEqual(snapshot(self.paper), before)

    def test_current_crlf_setup_and_round_keep_the_actual_bytes(self):
        folder = self.root / "checkout"
        folder.mkdir()
        shutil.copyfile(EXAMPLE / "main.tex", folder / "main.tex")
        style = folder / "tracked.sty"
        data = CURRENT.replace(b"\n", b"\r\n")
        self.assertNotEqual(data, CURRENT)
        style.write_bytes(data)
        stamp = style.stat().st_mtime_ns
        result = setup.setup(folder, "heat", "main.tex", "latexmk -pdf", False)
        self.assertNotIn("tracked.sty", result["written"])
        status = macros.Macros(folder).status()
        self.assertEqual((status["macros"], status["sha256"]), ("current", digest(data)))
        self.assertEqual(macros.Macros(folder).begin(digest(data))["macros"], "current")
        self.style.write_bytes(data)
        self.build_output()
        self.assertEqual(version.version(self.paper, exit_code=0)["version"], "v1")
        notes = json.loads((EXAMPLE / "fixtures/notes1.json").read_text(encoding="utf-8"))
        self.assertEqual(page.intake(self.paper, notes[:1], "Author")["written"], ["N1"])
        apply.apply(self.paper, ROUND1[:1])
        decide.decide(self.paper, [{"change": "C1", "decision": "rejected", "via": "chat"}], "Author")
        self.build_output()
        self.assertEqual(version.version(self.paper, exit_code=0)["version"], "v2")
        self.assertEqual(page.seed(self.paper)["counts"]["versions"], 2)
        self.assertEqual((style.read_bytes(), style.stat().st_mtime_ns), (data, stamp))
        self.assertEqual(self.style.read_bytes(), data)

    def test_a_fresh_setup_never_installs_over_a_legacy_crlf_copy(self):
        for release in HISTORICAL:
            with self.subTest(sha=digest(release)):
                folder = self.root / digest(release)
                folder.mkdir()
                shutil.copyfile(EXAMPLE / "main.tex", folder / "main.tex")
                (folder / "tracked.sty").write_bytes(release.replace(b"\n", b"\r\n"))
                before = snapshot(folder)
                with self.assertRaisesRegex(UsageError, r"tracked\.sty already exists"):
                    setup.setup(folder, "heat", "main.tex", "latexmk -pdf", False)
                self.assertEqual(snapshot(folder), before)

    def test_legacy_crlf_requires_raw_consent_and_restores_raw_bytes(self):
        for release in HISTORICAL:
            with self.subTest(sha=digest(release)):
                data = release.replace(b"\n", b"\r\n")
                self.style.write_bytes(data)
                state = self.status()
                self.assertEqual((state["macros"], state["sha256"]), ("legacy", digest(data)))
                before = snapshot(self.paper)
                self.pt("upgrade-macros", "--from-sha256", digest(release), refused=True)
                self.assertEqual(snapshot(self.paper), before)
                self.begin(data)
                self.pt("cancel-upgrade")
                self.assertEqual(self.style.read_bytes(), data)
                self.begin(data)
                self.build_output()
                self.finish(1, refused=True)
                self.assertEqual(self.style.read_bytes(), data)
                self.begin(data)
                self.build_output()
                self.finish()
                self.assertEqual(self.style.read_bytes(), CURRENT)
                self.assertEqual(record.read_events(self.paper), [])

    def test_normalizing_only_for_classification_does_not_hide_a_concurrent_edit(self):
        self.begin(OLD.replace(b"\n", b"\r\n"))
        self.style.write_bytes(CURRENT.replace(b"\n", b"\r\n"))
        self.build_output()
        before = snapshot(self.paper)
        self.finish(refused=True)
        self.pt("cancel-upgrade", refused=True)
        self.assertEqual(snapshot(self.paper), before)

    def test_consent_does_not_transfer_to_a_different_recognized_release(self):
        self.style.write_bytes(FIRST)
        approved = self.status()["sha256"]
        self.style.write_bytes(OLD)
        before = snapshot(self.paper)
        self.pt("upgrade-macros", refused=True)
        self.pt("upgrade-macros", "--from-sha256", approved, refused=True)
        self.assertEqual(snapshot(self.paper), before)

    def test_cancel_survives_a_restart_and_duplicate_start_cannot_replace_the_backup(self):
        self.begin(FIRST)
        before = snapshot(self.paper)
        self.pt("upgrade-macros", "--from-sha256", digest(FIRST), refused=True)
        self.assertEqual(snapshot(self.paper), before)
        self.pt("cancel-upgrade")
        self.assertEqual(self.style.read_bytes(), FIRST)
        self.assertEqual(self.status()["macros"], "legacy")
        self.begin(FIRST)
        self.build_output()
        self.finish()
        self.assertEqual(self.style.read_bytes(), CURRENT)

    def test_a_concurrent_edit_survives_cancel_and_both_build_outcomes(self):
        self.begin()
        self.style.write_bytes(CUSTOM)
        self.build_output()
        before = snapshot(self.paper)
        self.finish(0, refused=True)
        self.finish(1, refused=True)
        self.pt("cancel-upgrade", refused=True)
        self.assertEqual(snapshot(self.paper), before)
        self.assertEqual(self.status()["macros"], "pending")
        # The author resolves the edit. The original is still there for a safe cancellation.
        self.style.write_bytes(CURRENT)
        self.pt("cancel-upgrade")
        self.assertEqual(self.style.read_bytes(), OLD)

    def test_cancel_and_finish_do_not_undo_an_authors_deletion(self):
        self.begin()
        self.style.unlink()
        before = snapshot(self.paper)
        self.finish(1, refused=True)
        self.pt("cancel-upgrade", refused=True)
        self.assertEqual(snapshot(self.paper), before)
        self.assertFalse(self.style.exists())
        self.assertEqual(self.status()["macros"], "pending")

    def test_unsafe_macros_block_revisions_but_do_not_lose_author_actions(self):
        notes = json.loads((EXAMPLE / "fixtures" / "notes1.json").read_text(encoding="utf-8"))
        decisions = decide.load_decisions(EXAMPLE / "fixtures" / "finalize1.json")
        self.build_output()
        version.version(self.paper, exit_code=0)
        page.intake(self.paper, notes[:1], "A. Author")
        apply.apply(self.paper, ROUND1[:2])
        self.build_output(pdf=b"%PDF-1.5 proposed")
        version.version(self.paper, exit_code=0)
        exports = record.export(self.paper)
        events = {"E1": {"kind": "decision", "ref": "C1", "decision": "rejected", "note": "Keep it."}}
        self.style.write_bytes(OLD)
        self.assertEqual(page.drain(self.paper, events, "A. Author")["written"], 1)
        pending = page.pending(self.paper, events)
        self.assertEqual([d["change"] for d in pending["decisions"]], ["C1"])
        history = record.read_events(self.paper)
        settings = (self.paper / ".papertracked/paper.json").read_bytes()
        source = self.main.read_bytes()
        for state in ("legacy", "unknown", "missing", "pending"):
            if state == "unknown":
                self.style.write_bytes(CUSTOM)
            elif state == "missing":
                self.style.unlink()
            elif state == "pending":
                self.begin()
            self.build_output()
            before = snapshot(self.paper)
            operations = ((apply.apply, ROUND1[2:]),
                          (page.intake, notes[1:], "A. Author"), (page.seed,))
            if state == "pending":
                operations += ((decide.decide, decisions, "A. Author"),)
            for fn, *args in operations:
                with self.subTest(macros=state, operation=fn.__name__), self.assertRaises(UsageError):
                    fn(self.paper, *args)
            with self.subTest(macros=state, operation="version"), self.assertRaises(UsageError):
                version.version(self.paper, exit_code=0)
            self.assertEqual(snapshot(self.paper), before)
            self.assertEqual(record.export(self.paper), exports)
            if state != "pending":
                # Author-approved decisions can remove a broken tag even if recording must still wait.
                copy = self.root / state
                shutil.copytree(self.paper, copy)
                choice, = pending["decisions"]
                decided, = decide.decide(copy, [choice], "A. Author")
                self.assertEqual((decided["change"], decided["decision"]), ("C1", "rejected"))
                self.assertEqual(decide.check(copy), {"pending": ["C2"], "problems": []})
                self.assertEqual(record.read_events(copy)[:-1], history)
                self.assertEqual(record.read_events(copy)[-1]["event"], "decided")
                self.assertEqual(page.pending(copy, events)["decisions"], [])
                saved = snapshot(copy)
                with self.assertRaises(UsageError):
                    version.version(copy, exit_code=0)
                self.assertEqual(snapshot(copy), saved)
        self.finish()
        self.assertEqual(page.drain(self.paper, events, "A. Author")["written"], 0)
        self.assertEqual(page.pending(self.paper, events), pending)
        self.assertEqual(record.read_events(self.paper), history)
        self.assertEqual((self.paper / ".papertracked/paper.json").read_bytes(), settings)
        self.assertEqual(self.main.read_bytes(), source)
        self.assertEqual(page.seed(self.paper)["counts"]["versions"], 2)


class Rebuild(UpgradeCase):
    def test_identical_preexisting_outputs_cannot_pass_on_a_clock_ahead_of_ours(self):
        for rebuilt in (None, self.pdf, self.log):
            with self.subTest(rebuilt=rebuilt):
                self.build_output()
                future = time.time() + 3600
                for path in (self.pdf, self.log):
                    os.utime(path, (future, future))
                self.begin()
                if rebuilt:
                    rebuilt.write_bytes(rebuilt.read_bytes() + b"\n")
                self.finish(refused=True)
                self.assertEqual(self.style.read_bytes(), OLD)
                self.assertEqual(self.status()["macros"], "legacy")
                self.assertEqual(record.read_events(self.paper), [])

    def test_missing_outputs_nonzero_exit_errors_and_unsettled_tags_restore_the_original(self):
        for reason in ("missing", "nonzero", "! Undefined control sequence.", version.WARNING):
            with self.subTest(reason=reason):
                self.begin(FIRST)
                if reason != "missing":
                    self.build_output(reason)
                self.finish(1 if reason == "nonzero" else 0, refused=True)
                self.assertEqual(self.style.read_bytes(), FIRST)
                self.assertEqual(self.status()["macros"], "legacy")
                self.assertEqual(record.read_events(self.paper), [])

    def pdflatex(self):
        return subprocess.run(["pdflatex", "-interaction=nonstopmode", "-file-line-error", "main.tex"],
                              cwd=self.main.parent, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)

    @unittest.skipUnless(shutil.which("pdflatex"), "pdflatex is missing")
    def test_a_real_rebuild_can_finish_an_upgrade_and_record_a_version(self):
        self.main.write_text("\\documentclass{article}\n\\usepackage{tracked}\n"
                             "\\begin{document}\nA short example.\\end{document}\n", encoding="utf-8")
        self.style.write_bytes(OLD)
        original = self.pdflatex()
        self.assertEqual(original.returncode, 0, original.stdout[-2000:])
        self.begin()
        rebuilt = self.pdflatex()
        self.assertEqual(rebuilt.returncode, 0, rebuilt.stdout[-2000:])
        self.finish(rebuilt.returncode)
        self.assertEqual(self.status()["macros"], "current")
        self.assertEqual(record.read_events(self.paper), [])
        self.assertEqual(version.version(self.paper, exit_code=rebuilt.returncode)["version"], "v1")

    @unittest.skipUnless(shutil.which("pdflatex"), "pdflatex is missing")
    def test_a_real_collision_reports_the_command_and_recovers_the_exact_prior_copy(self):
        self.main.write_text("\\documentclass{article}\n\\newcommand{\\chg}[1]{\\typeout{KEPT #1}}\n"
                             "\\usepackage{tracked}\n\\begin{document}\nFirst \\chg{revised} sentence.\n"
                             "\\end{document}\n", encoding="utf-8")
        source = self.main.read_bytes()
        self.style.write_bytes(OLD)
        original = self.pdflatex()
        self.assertEqual(original.returncode, 0, original.stdout[-2000:])
        self.assertNotIn("KEPT revised", self.log.read_text(encoding="utf-8", errors="replace"))
        self.begin()
        rebuilt = self.pdflatex()
        self.assertNotEqual(rebuilt.returncode, 0, rebuilt.stdout[-2000:])
        self.assertTrue(self.pdf.is_file(), "nonstopmode can leave a PDF even on this error")
        self.assertIn("KEPT revised", self.log.read_text(encoding="utf-8", errors="replace"))
        result = self.finish(rebuilt.returncode, refused=True)
        self.assertIn("\\chg is already defined", result.stderr)
        self.assertEqual(self.main.read_bytes(), source)
        self.assertEqual(self.style.read_bytes(), OLD)
        self.assertEqual(self.status()["macros"], "legacy")
        self.assertEqual(record.read_events(self.paper), [])
        self.pt("seed", refused=True)


class Paths(UpgradeCase):
    main_name = "sections/paper/main.tex"

    def test_the_nested_main_owns_its_macros_and_outputs(self):
        other = self.paper / "tracked.sty"
        other.write_bytes(CUSTOM)
        self.begin()
        self.build_output()
        self.finish()
        self.assertEqual(other.read_bytes(), CUSTOM)
        self.assertEqual(self.style.read_bytes(), CURRENT)
        self.assertEqual(version.version(self.paper, exit_code=0)["version"], "v1")
        entry, = page.seed(self.paper)["pdfs"]
        self.assertEqual(entry["file"], ".papertracked/pdfs/" + digest(self.pdf.read_bytes()) + ".pdf")
        self.assertEqual((self.paper / entry["file"]).read_bytes(), self.pdf.read_bytes())

    def test_a_changed_main_cannot_redirect_recovery(self):
        self.begin()
        settings = self.paper / ".papertracked/paper.json"
        original = settings.read_bytes()
        other = self.paper / "tracked.sty"
        other.write_bytes(CURRENT)
        shutil.copy(self.main, self.paper)
        settings.write_text(json.dumps(dict(record.paper_settings(self.paper), main="main.tex")), encoding="utf-8")
        before = snapshot(self.paper)
        self.pt("cancel-upgrade", refused=True)
        self.finish(refused=True)
        self.assertEqual(snapshot(self.paper), before)
        settings.write_bytes(original)
        self.pt("cancel-upgrade")
        self.assertEqual(self.style.read_bytes(), OLD)
        self.assertEqual(other.read_bytes(), CURRENT)

    def test_an_outside_main_cannot_redirect_an_upgrade(self):
        outside = self.root / "outside"
        outside.mkdir()
        shutil.copy(self.main, outside)
        (outside / "tracked.sty").write_bytes(OLD)
        settings = self.paper / ".papertracked/paper.json"
        for main in ("../outside/main.tex", str(outside / "main.tex")):
            with self.subTest(main=main):
                settings.write_text(json.dumps(dict(record.paper_settings(self.paper), main=main)), encoding="utf-8")
                self.assert_untouched()

    def assert_untouched(self):
        before = snapshot(self.root)
        self.pt("upgrade-macros", "--from-sha256", digest(OLD), refused=True)
        self.assertEqual(snapshot(self.root), before)

    def test_do_not_replace_a_hard_link_even_when_the_bytes_are_known(self):
        other = self.root / "another.sty"
        other.write_bytes(OLD)
        self.style.unlink()
        self.style.hardlink_to(other)
        self.assert_untouched()
        self.assertTrue(self.style.samefile(other))

    def test_do_not_follow_a_symlink_to_a_known_file_or_replace_a_dangling_link(self):
        other = self.root / "another.sty"
        other.write_bytes(OLD)
        self.style.unlink()
        try:
            self.style.symlink_to(other)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows did not grant symbolic link creation")
            raise
        self.assert_untouched()
        other.unlink()
        self.assert_untouched()

    def link_directory(self, link):
        outside = self.root / "outside"
        outside.mkdir()
        link_directory(link, outside)
        self.assertTrue(link.samefile(outside))
        return outside

    def test_a_linked_parent_cannot_redirect_the_macros(self):
        outside = self.link_directory(self.paper / "linked")
        shutil.copy(self.main, outside)
        (outside / "tracked.sty").write_bytes(OLD)
        settings = dict(record.paper_settings(self.paper), main="linked/main.tex")
        (self.paper / ".papertracked/paper.json").write_text(json.dumps(settings), encoding="utf-8")
        self.assert_untouched()

    def test_the_recovery_copy_cannot_go_to_a_linked_work_folder(self):
        self.style.write_bytes(OLD)
        (self.paper / ".papertracked/work").rename(self.root / "prior-work")
        self.link_directory(self.paper / ".papertracked/work")
        self.assert_untouched()

    def test_a_linked_record_folder_cannot_receive_a_version_outside_the_paper(self):
        self.build_output()
        directory = record.record_dir(self.paper)
        directory.rmdir()
        self.link_directory(directory)
        before = snapshot(self.root)
        self.pt("version", "--exit-code", "0", refused=True)
        self.assertEqual(snapshot(self.root), before)
