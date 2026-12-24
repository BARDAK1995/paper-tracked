"""Exercise explicit file selection on a disposable Git index. No history or transport."""
import hashlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import snapshot  # noqa: E402
from isolated import environment  # noqa: E402
from papertracked import UsageError, apply, decide, local, page, record, setup, storage, tex, version  # noqa: E402
from test_integrity import choice, edit  # noqa: E402

MAIN = "article draft/main.tex"
STYLE = "article draft/tracked.sty"
PDF = "article draft/main.pdf"
SETTINGS = ".papertracked/paper.json"
GUIDE = ".papertracked/style.md"
IGNORE = ".papertracked/.gitignore"
SOURCE = b"\\documentclass{article}\n\\begin{document}\nAlpha. Another passage.\n\\end{document}\n"
ADDRESS = "https://example.invalid/review/one"


class SharingCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pt-selection-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = environment(self.root / "profile")
        self.env.update(GIT_CEILING_DIRECTORIES=str(self.root), GIT_ALLOW_PROTOCOL="", GIT_OPTIONAL_LOCKS="0",
                        GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.autocrlf", GIT_CONFIG_VALUE_0="false")
        for key in ("TEXMFHOME", "TEXMFCONFIG", "TEXMFVAR"):
            self.env[key] = str(self.root / key)

    def render(self, folder):
        for _ in range(2):
            run = subprocess.run(["pdflatex", "-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode",
                                  "main.tex"], cwd=folder, env=self.env, timeout=60, capture_output=True)
            self.assertEqual(run.returncode, 0, run.stdout[-800:])
        return run.returncode


@unittest.skipUnless(shutil.which("git"), "Git is needed for a disposable index")
class FileSelection(SharingCase):
    def git(self, *argv, code=0):
        # An allowlist and a fresh directory with no templates or inherited Git state.
        self.assertIn(argv[0], {"init", "add", "check-ignore", "ls-files", "checkout-index"})
        self.assertEqual(self.paper.resolve().parent, self.root.resolve())
        self.assertFalse(self.paper.is_symlink())
        if argv[0] == "init":
            self.assertFalse((self.paper / ".git").exists())
        else:
            self.assertTrue((self.paper / ".git").is_dir())
            self.assertFalse((self.paper / ".git").is_symlink())
        result = subprocess.run(["git", *argv], cwd=self.paper, env=self.env,
                                capture_output=True, timeout=20, stdin=subprocess.DEVNULL)
        self.assertEqual(result.returncode, code, (argv, result.stderr))
        self.assertFalse(any(f.is_file() for f in (self.paper / ".git/refs").rglob("*")))
        self.assertFalse((self.paper / ".git/packed-refs").exists())
        return result.stdout

    def init(self, name, tracked=False, private=False):
        self.paper = p = self.root / name
        (p / MAIN).parent.mkdir(parents=True)
        (p / MAIN).write_bytes(SOURCE)
        (p / "other.md").write_bytes(b"Original unrelated work\n")
        (p / "unrelated.md").write_bytes(b"Author-only notes\n")
        self.git("init", "--quiet", "--template=")
        if tracked:
            (p / PDF).write_bytes(b"Earlier tracked PDF")
            self.git("add", "--", PDF)
        (p / ".gitignore").write_bytes(b"*.pdf\n*.aux\n*.log\n")
        self.git("add", "--", MAIN, ".gitignore", "other.md")
        (p / "other.md").write_bytes(b"Unrelated changes still here\n")
        if private:
            (p / GUIDE).parent.mkdir()
            (p / GUIDE).write_bytes(b"Pre-existing private author guide\n")
        return p

    def index(self):
        entries = self.git("ls-files", "--stage", "-z").split(b"\0")
        self.assertEqual(entries.pop(), b"")
        files = {}
        for entry in entries:
            fields, name = entry.split(b"\t", 1)
            mode, oid, stage = fields.decode().split()
            self.assertEqual((mode, stage), ("100644", "0"))
            self.assertNotIn(name.decode(), files)
            files[name.decode()] = oid
        return files

    def materialize(self, expected, name):
        destination = self.root / name
        destination.mkdir()
        index = self.index()
        self.assertEqual(set(index), set(expected))
        self.git("checkout-index", "--all", "--prefix=" + destination.as_posix() + "/")
        files = {path.relative_to(destination).as_posix(): path.read_bytes()
                 for path in destination.rglob("*") if path.is_file()}
        self.assertEqual(set(files), set(expected))
        for path, content in files.items():
            self.assertEqual(content, b"Original unrelated work\n" if path == "other.md" else (self.paper / path).read_bytes())
            payload = b"blob " + str(len(content)).encode() + b"\0" + content
            self.assertEqual(index[path], hashlib.sha1(payload).hexdigest())
        return destination

    def stage_paper(self, tracked, private):
        p = self.paper
        files = [MAIN, STYLE, SETTINGS, IGNORE]
        if not private:
            files.append(GUIDE)
        if tracked:
            files.append(PDF)
        files.extend(sorted(path.relative_to(p).as_posix() for path in record.record_dir(p).glob("*.jsonl")))
        self.assertTrue(all((p / path).is_file() for path in files))
        self.git("add", "--", *files)
        return set(files) | {"other.md", ".gitignore"}

    @unittest.skipUnless(shutil.which("pdflatex"), "pdfLaTeX is needed to check the other computer's source")
    def test_initial_and_later_selections_reproduce_the_paper_without_any_private_cache(self):
        for kind in ("local", "hosted"):
            for tracked in (False, True):
                with self.subTest(kind=kind, tracked=tracked):
                    name = kind + str(tracked)
                    p = self.init(name, tracked=tracked, private=tracked)
                    initial = self.index()
                    setup.setup(p, "heat", MAIN, "pdflatex main.tex", True, desk=kind)
                    self.assertEqual(self.index(), initial)
                    self.assertEqual((p / IGNORE).read_bytes().splitlines().count(b"/pdfs/"), 1)
                    if tracked:
                        self.assertEqual((p / GUIDE).read_bytes(), b"Pre-existing private author guide\n")
                    with local.exclusive(p, "record"):
                        built = self.render((p / MAIN).parent)
                        self.assertEqual(version.version(p, exit_code=built)["version"], "v1")
                    if kind == "hosted":
                        page.stage(p)
                        page.address(p, ADDRESS, "Original")
                    else:
                        with local.exclusive(p, "server"):
                            pass
                    self.assertEqual(self.index(), initial)
                    settings = record.paper_settings(p)
                    v1 = (p / PDF).read_bytes()
                    expected = self.stage_paper(tracked, private=tracked)
                    first = self.materialize(expected, name + "-first")
                    self.assertEqual(record.paper_settings(first), settings)
                    self.assertEqual(record.read_events(first), record.read_events(p))
                    self.assertTrue(all(row["commit"] is None for row in record.read_events(first) if row["event"] == "version"))
                    self.assertIn(b"\\usepackage{tracked}", (first / MAIN).read_bytes())
                    if kind == "hosted":
                        self.assertEqual(page.address(first)["url"], ADDRESS)
                    self.assertEqual((first / PDF).is_file(), tracked)
                    self.assertFalse((first / ".papertracked/pdfs").exists())
                    stat = storage.prepare(first)
                    self.assertEqual(stat["preserved"], ["v1"] if tracked else [])
                    self.assertEqual(stat["missing"], [] if tracked else ["v1"])
                    self.assertEqual(self.render((first / MAIN).parent), 0)
                    first_index = self.index()
                    apply.apply(p, [dict(edit(), file=MAIN)])
                    rc = self.render((p / MAIN).parent)
                    self.assertEqual(version.version(p, exit_code=rc)["version"], "v2")
                    self.assertNotEqual((p / PDF).read_bytes(), v1)
                    self.assertEqual(self.index(), first_index)
                    cached = list((p / ".papertracked/pdfs").glob("*.pdf"))
                    self.assertEqual(len(cached), 2)
                    for path in [p / ".papertracked/work/record.lock", *cached]:
                        self.git("check-ignore", "--quiet", "--", path.relative_to(p).as_posix())
                    self.git("check-ignore", "--quiet", "--", PDF, code=1 if tracked else 0)
                    expected = self.stage_paper(tracked, private=tracked)
                    second = self.materialize(expected, name + "-second")
                    self.assertEqual(record.read_events(second), record.read_events(p))
                    self.assertEqual(record.paper_settings(second), settings)
                    self.assertEqual(decide.check(second), {"pending": ["C1"], "problems": []})
                    self.assertEqual(self.render((second / MAIN).parent), 0)
                    self.assertEqual((p / "other.md").read_bytes(), b"Unrelated changes still here\n")
                    self.assertFalse(any(name in expected for name in ("unrelated.md", ".papertracked/page.html")))
                    self.assertFalse(any(path.startswith((".papertracked/work/", ".papertracked/desk/",
                                                         ".papertracked/pdfs/")) for path in expected))

    def test_a_previously_tracked_cache_remains_in_the_index_despite_ignore_rules(self):
        p = self.init("protected")
        target = p / ".papertracked/pdfs" / ("0" * 64 + ".pdf")
        target.parent.mkdir(parents=True)
        (p / ".gitignore").write_bytes(b"*.sty\n")
        target.write_bytes(b"Previously indexed cache")
        rel = target.relative_to(p).as_posix()
        self.git("add", "--", rel)
        before = self.index()
        (p / IGNORE).write_bytes(b"/pdfs/\n")
        self.assertIn(rel, self.index())
        self.git("check-ignore", "--quiet", "--no-index", "--", rel)
        self.git("check-ignore", "--quiet", "--", rel, code=1)
        self.assertEqual(self.index(), before)

    def test_an_ignored_required_style_is_detected_without_forcing_inclusion(self):
        p = self.init("ignored")
        (p / ".gitignore").write_bytes(b"*.sty\n")
        setup.setup(p, "heat", MAIN, "pdflatex main.tex", True, desk="hosted")
        before = self.index()
        self.git("check-ignore", "--quiet", "--", STYLE)
        self.git("add", "--", STYLE, code=1)
        self.assertNotIn(STYLE, self.index())
        self.assertEqual(self.index(), before)

    def test_partial_setup_copies_preserve_history_and_require_the_original_settings(self):
        p = self.init("partial")
        setup.setup(p, "heat", MAIN, "pdflatex main.tex", True)
        source = p / MAIN
        source.with_suffix(".pdf").write_bytes(b"%PDF-1.5 first")
        source.with_suffix(".log").write_bytes(b"Output written on main.pdf (1 page, 220 bytes).\n")
        version.version(p, exit_code=0)
        op, = record.record_dir(p).glob("*.jsonl")
        self.git("add", "--", MAIN, op.relative_to(p).as_posix())
        incomplete = self.materialize({MAIN, op.relative_to(p).as_posix(), "other.md", ".gitignore"}, "incomplete")
        original = snapshot(incomplete)
        self.assertIn(b"\\usepackage{tracked}", (incomplete / MAIN).read_bytes())
        self.assertFalse((incomplete / STYLE).exists())
        with self.assertRaises(UsageError):
            setup.setup(incomplete, "heat", MAIN, "pdflatex main.tex", True)
        self.assertEqual(snapshot(incomplete), original)
        with self.assertRaises(UsageError):
            record.paper_settings(incomplete)
        for path in (SETTINGS, STYLE, IGNORE, GUIDE):
            shutil.copyfile(p / path, incomplete / path)
        self.assertEqual(record.paper_settings(incomplete), record.paper_settings(p))
        self.assertEqual(record.read_events(incomplete), record.read_events(p))
        self.assertEqual(storage.prepare(incomplete)["missing"], ["v1"])


@unittest.skipUnless(shutil.which("pdflatex") and shutil.which("pdftotext"), "pdfLaTeX and pdftotext are needed")
class Submission(SharingCase):
    def test_resolved_submission_copy_builds_without_a_desk_or_the_tracking_package(self):
        p = self.root / "review"
        p.mkdir()
        (p / "main.tex").write_bytes(SOURCE)
        setup.setup(p, "heat", "main.tex", "pdflatex main.tex", False)
        apply.apply(p, [edit(), edit("Another", "A second")])
        decide.decide(p, [choice(), choice("C2", "rejected")], "Author")
        self.assertEqual(decide.check(p), {"pending": [], "problems": []})
        before = snapshot(p)
        src = (p / "main.tex").read_bytes()
        self.assertFalse(tex.find_tags(src.decode()))
        self.assertEqual(src.count(b"\\usepackage{tracked}\n"), 1)
        submission = self.root / "submission"
        submission.mkdir()
        clean = src.replace(b"\\usepackage{tracked}\n", b"")
        self.assertEqual(clean, SOURCE.replace(b"Alpha", b"Gamma"))
        (submission / "main.tex").write_bytes(clean)
        self.assertEqual(list(submission.iterdir()), [submission / "main.tex"])
        self.render(submission)
        self.assertNotIn(b"tracked.sty", (submission / "main.log").read_bytes())
        pdf = subprocess.run(["pdftotext", "main.pdf", "-"], cwd=submission, env=self.env,
                             capture_output=True, timeout=30, check=True)
        self.assertIn("Gamma. Another passage.", " ".join(pdf.stdout.decode().split()))
        self.assertEqual(snapshot(p), before)


if __name__ == "__main__":
    unittest.main()
