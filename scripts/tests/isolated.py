"""Build a disposable installation outside the checkout, without an active profile or package index."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src/papertracked"


def environment(work):
    """Child processes get a temporary home and no inherited API keys, Python paths or virtualenv."""
    keep = {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATH", "PATHEXT", "OS", "NUMBER_OF_PROCESSORS",
            "PROCESSOR_ARCHITECTURE", "LANG", "LC_ALL"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    for key in ("HOME", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
                "XDG_DATA_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "TMPDIR"):
        path = work / key
        path.mkdir(parents=True)
        env[key] = str(path)
    env.update(TMP=env["TMPDIR"], TEMP=env["TMPDIR"], USERPROFILE=env["HOME"], CI="1",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               DISABLE_UPDATES="1", DISABLE_AUTOUPDATER="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
               PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", PIP_NO_INDEX="1", UV_OFFLINE="1")
    return env


def execute(args, cwd, env, *, expected=0, timeout=90):
    result = subprocess.run(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if result.returncode != expected:
        raise AssertionError(f"{args} exited {result.returncode}, expected {expected}\n{result.stdout}\n{result.stderr}")
    return result


def build(source, output, env, *args):
    execute(["uv", "build", "--offline", "--no-config", "--no-cache", "--no-index", "--no-sources",
             "--no-python-downloads", "--python", sys.executable, "--out-dir", output, *args, source],
            output.parent, env)


class Installed(unittest.TestCase):
    """The only application the customer can import is in a new, unseeded virtual environment."""

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="pt-dist-")
        cls.addClassCleanup(tmp.cleanup)
        cls.work = Path(tmp.name)
        cls.env = environment(cls.work / "profile")
        dist = cls.work / "dist"
        with tempfile.TemporaryDirectory(dir=cls.work, prefix="clean source ") as folder:
            source = Path(folder)
            for name in ("pyproject.toml", "LICENSE", "README.md"):
                shutil.copyfile(ROOT / name, source / name)
            shutil.copytree(ROOT / "LICENSES", source / "LICENSES", symlinks=True)
            (source / "docs").mkdir()
            shutil.copyfile(ROOT / "docs/PYPI.md", source / "docs/PYPI.md")
            shutil.copytree(PACKAGE, source / "src/papertracked", ignore=shutil.ignore_patterns("__pycache__"),
                            symlinks=True)
            # An accidental broad inclusion must fail the archive inventory.
            (source / "private-test-only.md").write_text("unrelated working material", encoding="utf-8")
            build(source, dist, cls.env)
        cls.wheel, = dist.glob("*.whl")
        cls.sdist, = dist.glob("*.tar.gz")
        cls.venv = cls.work / "engine env"
        cls.bin = cls.venv / ("Scripts" if os.name == "nt" else "bin")
        cls.python = cls.bin / ("python.exe" if os.name == "nt" else "python")
        cls.engine = cls.bin / ("papertracked.exe" if os.name == "nt" else "papertracked")
        execute([sys.executable, "-I", "-B", "-m", "venv", "--without-pip", cls.venv], cls.work, cls.env)
        execute([sys.executable, "-I", "-B", "-m", "pip", "--isolated", "--python", cls.python, "install",
                 "--no-deps", "--no-compile", "--no-cache-dir", "--no-index", "--disable-pip-version-check",
                 cls.wheel], cls.work, cls.env)
        cls.env["PATH"] = str(cls.bin) + os.pathsep + cls.env["PATH"]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=self.work, prefix="author workspace ")
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        self.paper = self.cwd / "example paper"
        self.paper.mkdir()
        for filename in ("main.tex", "refs.bib"):
            shutil.copyfile(ROOT / "example" / filename, self.paper / filename)

    def pt(self, *args, expected=0):
        return execute([self.engine, *args], self.cwd, self.env, expected=expected)

    def register(self, *options, desk=None):
        return self.pt(*options, "setup", "--paper", self.paper, "--name", "heat", "--main", "main.tex",
                       "--build", "latexmk -pdf", "--commit-rounds", "no",
                       *(["--desk", desk] if desk is not None else []))

    def build_version(self, name):
        """The caller supplies the status of a real, completed TeX build."""
        built = execute(["latexmk", "-pdf", "-interaction=nonstopmode", "main.tex"],
                        self.paper, self.env, timeout=300)
        result = self.pt("version", "--paper", self.paper, "--exit-code", str(built.returncode))
        data = json.loads(result.stdout)
        self.assertEqual((data["version"], data["errors"]), (name, []))
        self.assertGreater(data["pages"], 0)
        return (self.paper / "main.pdf").read_bytes()
