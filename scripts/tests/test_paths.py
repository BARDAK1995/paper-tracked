"""The source command reports its engine location and resolves only usable home directories."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import EXAMPLE, PACKAGE, ROUND1, PaperCase, link_directory, run_pt, snapshot  # noqa: E402
from papertracked import UsageError, locate, tex, version  # noqa: E402
from papertracked import API_VERSION, PACKAGE_ROOT, __version__, apply, cli as pt, decide, local_path, setup  # noqa: E402


class HomeDir(unittest.TestCase):
    def test_default_value_resolves_under_the_user_home(self):
        self.assertEqual(pt.home_dir("~/papertracked"), Path.home() / "papertracked")

    def test_tilde_alone_is_the_user_home(self):
        self.assertEqual(pt.home_dir("~"), Path.home())

    def test_absolute_path_is_kept(self):
        absolute = Path.home() / "elsewhere"
        self.assertEqual(pt.home_dir(str(absolute)), absolute)

    def test_unfilled_placeholder_is_refused(self):
        with self.assertRaisesRegex(pt.UsageError, "did not reach"):
            pt.home_dir("${user_config.home_dir}")

    def test_empty_value_is_refused(self):
        with self.assertRaisesRegex(pt.UsageError, "did not reach"):
            pt.home_dir("")

    def test_refusal_names_a_configure_command_that_works(self):
        # `claude plugin configure` needs the plugin's id, which joins its name and its marketplace.
        with self.assertRaises(pt.UsageError) as caught:
            pt.home_dir("${user_config.home_dir}")
        self.assertIn("claude plugin configure paper-tracked@paper-tracked", str(caught.exception))

    def test_relative_path_is_refused(self):
        with self.assertRaisesRegex(pt.UsageError, "neither"):
            pt.home_dir("papertracked")


class InfoCommand(unittest.TestCase):
    def test_the_engine_folder_holds_the_cli(self):
        self.assertEqual(PACKAGE_ROOT, PACKAGE)
        self.assertEqual(Path(pt.__file__).resolve().parent, PACKAGE)

    def test_info_prints_the_resolved_paths(self):
        result = run_pt("info", "--home", "~/papertracked")
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], f"PaperTracked {__version__}")
        self.assertEqual(lines[1], f"engine folder  {PACKAGE}")
        self.assertTrue(lines[2].startswith(f"home folder    {Path.home() / 'papertracked'} ("))
        self.assertIn(sys.executable, lines[3])
        self.assertEqual(API_VERSION, 2)
        self.assertRegex(lines[4], r"^API(?: version)?\s+2$")

    def test_info_refuses_an_unfilled_setting_with_exit_2(self):
        result = run_pt("info", "--home", "${user_config.home_dir}")
        self.assertEqual(result.returncode, 2)
        self.assertIn("home_dir setting did not reach", result.stderr)


@unittest.skipUnless(os.name == "nt", "Windows path semantics")
class WindowsComponents(unittest.TestCase):
    def test_reserved_basenames_and_streams_stop_before_any_filesystem_lookup(self):
        root = Path("sample")
        for name in ("NUL.tex", "NuL .tex", "nul", "AUX.sty", "prn.log", "com1.bib", "LPT9.name.tex",
                     "COM¹.tex", "LPT².tex", "COM³.tex", "CONIN$.txt", "conout$.json", "CON/file.tex",
                     "main.tex:notes", "main.tex::$DATA", "main.tex.", "file ", "part?.tex", "a|b.tex"):
            with self.subTest(name=name), patch.object(Path, "lstat", side_effect=AssertionError("unsafe lookup")) as stat:
                with self.assertRaises(pt.UsageError):
                    local_path(root, Path(name))
                stat.assert_not_called()

    def test_ordinary_nearby_names_are_usable(self):
        root = Path("sample")
        with patch.object(Path, "lstat", side_effect=FileNotFoundError):
            for name in ("auxiliary.tex", "counter.tex", "Com10.sty", "chapter.con.tex", "null.tex", "lpt-example.pdf"):
                self.assertEqual(local_path(root, Path(name)), root / name)


class SourceInventory(PaperCase):
    """Discovery ignores links. Supplying an alias explicitly never edits its target."""

    def setUp(self):
        super().setUp()
        self.folder = self.paper / "normal"
        self.folder.mkdir()
        self.inside = self.folder / "real.tex"
        self.inside.write_bytes(b"A regular passage.\n")
        self.external = self.root / "sibling" / "real.tex"
        self.external.parent.mkdir()
        self.external.write_bytes(b"Private sibling words.\n")

    def include(self, lines):
        data = self.main.read_bytes()
        self.main.write_bytes(data.replace(b"\\begin{document}", lines + b"\n\\begin{document}"))

    def deny(self, name, passage):
        edit = {"file": name, "old": passage, "new": "Changed", "why": "Test a named source."}
        before = snapshot(self.root)
        with self.assertRaises(UsageError):
            apply.apply(self.paper, [ROUND1[0], edit])
        self.assertEqual(snapshot(self.root), before)

    def ordinary_work(self):
        files = {p.relative_to(self.paper).as_posix() for p in tex.source_files(self.paper)}
        self.assertEqual(files, {"main.tex", "normal/real.tex"})
        self.assertEqual(decide.check(self.paper), {"pending": [], "problems": []})
        apply.apply(self.paper, ROUND1[:1])
        self.assertEqual(decide.check(self.paper), {"pending": ["C1"], "problems": []})
        decide.decide(self.paper, [{"change": "C1", "decision": "rejected", "via": "chat"}], "Author")
        self.build_output()
        self.assertEqual(version.version(self.paper, exit_code=0)["version"], "v1")
        self.assertEqual(self.external.read_bytes(), b"Private sibling words.\n")

    def test_includes_are_limited_to_regular_named_sources_in_the_inventory(self):
        self.include(b"\\input{../sibling/real}\n\\include{.papertracked/work/note}\n"
                     b"\\include{normal/real}\n\\input{normal/real.tex}")
        hidden = self.paper / ".papertracked/work/note.tex"
        hidden.parent.mkdir(exist_ok=True)
        hidden.write_bytes(b"Hidden synthetic note.\n")
        self.assertEqual([n for n, _ in locate.reading_order(self.paper, "main.tex")], ["main.tex", "normal/real.tex"])
        for text in ("Private sibling words", "Hidden synthetic note"):
            self.assertEqual(locate.locate(self.paper, text)["outcome"], "not_found")
        self.assertEqual(locate.locate(self.paper, "regular passage")["file"], "normal/real.tex")
        self.deny("../sibling/real.tex", "Private")
        self.deny(".papertracked/work/note.tex", "Hidden")
        self.deny("normal/../normal/real.tex", "regular")
        self.ordinary_work()
        apply.apply(self.paper, [{"file": "normal/real.tex", "old": "regular", "new": "clear", "why": "Clarify."}])
        self.assertIn(rb"\chg{C2}{regular}{clear}", self.inside.read_bytes())

    def test_directory_links_to_either_side_of_the_boundary_are_never_traversed(self):
        link_directory(self.paper / "inner", self.folder)
        link_directory(self.paper / "outer", self.external.parent)
        self.include(b"\\input{inner/real}\n\\include{outer/real}")
        self.assertEqual([n for n, _ in locate.reading_order(self.paper, "main.tex")], ["main.tex"])
        self.assertEqual(locate.locate(self.paper, "Private sibling words")["outcome"], "not_found")
        self.deny("inner/real.tex", "regular")
        self.deny("outer/real.tex", "Private")
        self.ordinary_work()

    def test_hardlinked_inputs_are_excluded_by_every_reader(self):
        shared = self.paper / "shared.tex"
        shared.hardlink_to(self.external)
        self.assertTrue(shared.samefile(self.external))
        self.include(b"\\input{shared}")
        self.assertEqual([n for n, _ in locate.reading_order(self.paper, "main.tex")], ["main.tex"])
        self.assertEqual(locate.locate(self.paper, "Private sibling words")["outcome"], "not_found")
        self.deny("shared.tex", "Private")
        self.ordinary_work()

    def test_preamble_symlinks_bare_alias_and_dangling_emacs_lock(self):
        lock = self.paper / ".#main.tex"
        try:
            lock.symlink_to("synthetic@localhost.123456:1700000000")
        except OSError as error:
            if getattr(error, "winerror", None) == 1314:
                self.skipTest("Windows did not grant symbolic link creation")
            raise
        self.assertTrue(lock.is_symlink())
        self.assertFalse(lock.exists())
        for name, target in (("preamble.tex", self.inside), ("outside.tex", self.external), ("alias", self.inside)):
            link = self.paper / name
            link.symlink_to(os.path.relpath(target, self.paper))
            self.assertTrue(link.samefile(target))
        self.include(b"\\input{preamble}\n\\include{outside}")
        self.assertEqual([n for n, _ in locate.reading_order(self.paper, "main.tex")], ["main.tex"])
        self.assertEqual(locate.locate(self.paper, "Private sibling words")["outcome"], "not_found")
        self.deny("preamble.tex", "regular")
        self.deny("outside.tex", "Private")
        self.deny("alias", "regular")
        self.ordinary_work()
        self.assertTrue(lock.is_symlink())
        self.assertEqual(self.inside.read_bytes(), b"A regular passage.\n")


class FileBoundaries(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pt-files-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.outside = self.root / "outside"
        self.outside.mkdir()
        self.events = self.root / "events.jsonl"
        self.events.write_bytes(b"")
        self.local = self.make_paper("codex")
        self.hosted = self.make_paper("claude")

    def make_paper(self, host):
        paper = self.root / host
        paper.mkdir()
        shutil.copyfile(EXAMPLE / "main.tex", paper / "main.tex")
        setup.setup(paper, "heat", "main.tex", "latexmk -pdf", False, desk="local" if host == "codex" else "hosted")
        (paper / "main.pdf").write_bytes(b"%PDF-1.5 test file\n")
        (paper / "main.log").write_text("Output written on main.pdf (1 page, 19 bytes).\n", encoding="utf-8")
        result = run_pt("version", "--paper", paper, "--exit-code", "0")
        self.assertEqual(result.returncode, 0, result.stderr)
        return paper

    def symlink(self, link, target):
        try:
            link.symlink_to(target)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows did not grant symbolic link creation")
            raise
        self.assertTrue(link.is_symlink())

    def reject(self, *args):
        before = snapshot(self.root)
        result = run_pt(*args)
        self.assertEqual(snapshot(self.root), before, "a refused operation changed a file")
        self.assertEqual(result.returncode, 2, (result.stdout, result.stderr))
        self.assertFalse(result.stdout.strip())
        self.assertTrue(result.stderr.strip())
        self.assertNotIn("Traceback", result.stderr)

    def reader(self, paper):
        if paper == self.local:
            return ["inbox", "--paper", paper]
        return ["fold", "--paper", paper, "--events", self.events]

    def test_inbox_and_fold_validate_both_destinations_before_writing(self):
        for paper in (self.local, self.hosted):
            meta = paper / ".papertracked"
            protected = [meta / "paper.json", meta / "style.md", next((meta / "record").glob("*.jsonl")),
                         paper / "main.tex", paper / "main.pdf", paper / "tracked.sty", paper / "new.tex",
                         paper / "next.pdf", meta / "reserved.json"]
            protected.append(next((meta / "pdfs").glob("*.pdf")))
            if paper == self.hosted:
                protected.append(self.events)
            for target in protected:
                with self.subTest(host=paper.name, target=target.name):
                    good = paper / "notes.json"
                    good.write_bytes((EXAMPLE / "fixtures/notes1.json").read_bytes())
                    self.reject(*self.reader(paper), "--notes", good, "--decisions", target)

    def test_inbox_and_fold_cannot_send_both_lists_to_one_file(self):
        for paper in (self.local, self.hosted):
            where = paper / "shared.json"
            for alias in (where, paper / ".papertracked" / ".." / where.name):
                with self.subTest(host=paper.name, alias=str(alias)):
                    self.reject(*self.reader(paper), "--notes", where, "--decisions", alias)
            if os.name == "nt":
                self.reject(*self.reader(paper), "--notes", where, "--decisions", paper / "SHARED.JSON")

    def test_separate_work_files_remain_usable_for_repeated_reads(self):
        for paper in (self.local, self.hosted):
            work = paper / ".papertracked/work"
            work.mkdir(exist_ok=True)
            notes, decisions = work / "notes.json", work / "decisions.json"
            for _ in range(2):
                result = run_pt(*self.reader(paper), "--notes", notes, "--decisions", decisions)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), {"notes": 0, "decisions": 0, "late_actions": []})
                for path in (notes, decisions):
                    self.assertEqual(json.loads(path.read_bytes()), [])

    def test_work_folder_link_never_redirects_either_output(self):
        for paper in (self.local, self.hosted):
            work = paper / ".papertracked/work"
            work.rename(self.root / (paper.name + "-saved-work"))
            link_directory(work, self.outside)
            self.reject(*self.reader(paper), "--notes", paper / "first.json", "--decisions", work / "decisions.json")

    def linked_file(self, create):
        for paper in (self.local, self.hosted):
            target = self.outside / (paper.name + ".json")
            # Valid old output in both cases, so the link is the reason for refusing.
            target.write_bytes(b'[{"change":"C1","decision":"accepted"}]\n')
            output = paper / "second.json"
            create(output, target)
            self.reject(*self.reader(paper), "--notes", paper / "first.json", "--decisions", output)
            self.assertTrue(output.samefile(target))
            style = paper / ".papertracked/style.md"
            style.unlink()
            create(style, target)
            self.reject("style", "--paper", paper, "--edits", EXAMPLE / "fixtures/round1.json")

    def test_linked_output_and_style_are_refused_even_for_regular_target_bytes(self):
        self.linked_file(Path.hardlink_to)

    def test_file_symlinks_cannot_redirect_a_write_or_style_read(self):
        self.linked_file(self.symlink)

    def test_home_link_cannot_redirect_consolidation(self):
        home = self.root / "home"
        (home / "record").mkdir(parents=True)
        link_directory(home / "record/heat", self.outside)
        self.reject("consolidate", "--paper", self.local, "--home", home)

    def test_consolidation_never_reuses_an_existing_fixed_temporary_name(self):
        home = self.root / "home"
        target = home / "record/heat"
        target.mkdir(parents=True)
        original, = (self.local / ".papertracked/record").glob("*.jsonl")
        occupied = target / ("." + original.stem + ".tmp")
        occupied.write_bytes(b"unrelated local work")
        result = run_pt("consolidate", "--paper", self.local, "--home", home)
        self.assertEqual(occupied.read_bytes(), b"unrelated local work")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((target / original.name).read_bytes(), original.read_bytes())

    def test_setup_apply_and_decide_preserve_an_unrelated_temporary_file(self):
        paper = self.root / "fresh"
        paper.mkdir()
        shutil.copyfile(EXAMPLE / "main.tex", paper / "main.tex")
        occupied = paper / ".main.tex.pt-tmp"
        occupied.write_bytes(b"unrelated local work")
        setup.setup(paper, "heat", "main.tex", "latexmk -pdf", False, desk="local")
        self.assertEqual(occupied.read_bytes(), b"unrelated local work")
        apply.apply(paper, ROUND1[:1])
        self.assertEqual(occupied.read_bytes(), b"unrelated local work")
        decide.decide(paper, [{"change": "C1", "decision": "accepted", "via": "chat"}], "A. Author")
        self.assertEqual(occupied.read_bytes(), b"unrelated local work")
        self.assertEqual(decide.check(paper), {"pending": [], "problems": []})


if __name__ == "__main__":
    unittest.main()
