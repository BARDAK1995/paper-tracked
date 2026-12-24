"""Shared fixtures of the tests."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parents[1]
SRC = REPO / "src"
PACKAGE = SRC / "papertracked"
EXAMPLE = REPO / "example"
sys.path.insert(0, str(SRC))

from papertracked import apply, setup, tex  # noqa: E402

ROUND1 = apply.load_edits(EXAMPLE / "fixtures" / "round1.json")
ORIGINAL = (EXAMPLE / "main.tex").read_text(encoding="utf-8")


def run_pt(*args, binary=False):
    """Run the source package as a module. Distribution tests run the installed command separately."""
    return subprocess.run([sys.executable, "-B", "-m", "papertracked", *args], cwd=SRC,
                          capture_output=True, encoding=None if binary else "utf-8", timeout=30)


def paper_copy(folder: Path) -> Path:
    """A copy of the example paper with the settings that setup writes."""
    folder.mkdir()
    for name in ("main.tex", "refs.bib"):
        shutil.copy(EXAMPLE / name, folder)
    shutil.copy(PACKAGE / "tex" / "tracked.sty", folder)
    work = folder / ".papertracked/work"
    work.mkdir(parents=True)
    (work / "record.lock").touch()
    (work.parent / ".gitignore").write_bytes(b"work/\npage.html\n/pdfs/\n")
    settings = {"record_format": 2, "desk": {"kind": "hosted"}, "paper": "heat", "main": "main.tex",
                "build": "latexmk -pdf", "commit_rounds": False}
    (folder / ".papertracked" / "paper.json").write_text(json.dumps(settings), encoding="utf-8")
    return folder


def without_tags(text: str, keep: str) -> str:
    """The text with every tag replaced by its old text (keep='old') or its new text (keep='new')."""
    for tag in reversed(tex.find_tags(text)):
        text = text[:tag.start] + getattr(tag, keep) + text[tag.end:]
    return text


def snapshot(folder: Path) -> dict:
    """Notice replacements, new files, deletions and changes to the bytes of any paper file."""
    files = {}
    for path in folder.rglob("*"):
        name = path.relative_to(folder).as_posix()
        if path.is_symlink():
            files[name] = ("link", os.readlink(path))
        elif path.is_file():
            files[name] = (path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
        else:
            files[name] = "directory"
    return files


def link_directory(link: Path, target: Path):
    """Use a real directory junction on Windows and a real symlink on POSIX."""
    if os.name == "nt":
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", link.name, os.path.relpath(target, link.parent)],
                       cwd=link.parent, check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)
    if not link.samefile(target):
        raise AssertionError("The directory link fixture did not reach its target.")


class PaperCase(unittest.TestCase):
    """An actual setup and disposable host build outputs. No tool runs a real user's build."""
    main_name = "main.tex"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pt-safety-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.paper = self.root / "test paper"
        self.main = self.paper / self.main_name
        self.main.parent.mkdir(parents=True)
        for name in ("main.tex", "refs.bib"):
            shutil.copy(EXAMPLE / name, self.main.parent)
        setup.setup(self.paper, "heat", self.main_name, "latexmk -pdf", False, desk="hosted")
        work = self.paper / ".papertracked/work"
        work.mkdir(exist_ok=True)
        (work / "record.lock").touch()
        self.style = self.main.with_name("tracked.sty")
        self.pdf = self.main.with_suffix(".pdf")
        self.log = self.main.with_suffix(".log")

    def build_output(self, message="", pdf=b"%PDF-1.5 fixture\n"):
        self.pdf.write_bytes(pdf)
        self.log.write_text(message + "\nOutput written on main.pdf (2 pages, 1234 bytes).\n", encoding="utf-8")

    def pt(self, command, *args, refused=False):
        done = run_pt(command, "--paper", str(self.paper), *args)
        self.assertEqual(done.returncode, 2 if refused else 0, (command, args, done.stdout, done.stderr))
        if refused:
            self.assertTrue(done.stderr.strip())
            self.assertFalse(done.stdout.strip(), "a refused command returned usable output")
        return done

    def status(self):
        before = snapshot(self.paper)
        state = json.loads(self.pt("status").stdout)
        self.assertEqual(snapshot(self.paper), before)
        self.assertIsInstance(state["needs_build"], bool)
        return state
