"""Inspect the built archives and run the installed application without a checkout on its path."""
import base64
import csv
import hashlib
import io
import json
import re
import shutil
import stat
import sys
import tarfile
import zipfile
from email.parser import BytesParser
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))

from isolated import Installed, PACKAGE, ROOT, build, execute  # noqa: E402

MODULES = "__init__ __main__ accept actions apply cli decide desk example inline local locate macros page record repair setup storage style tex version".split()
# SHA-256 of the exact files inside the integrity-checked npm tarballs
# pdfjs-dist@6.5.438 and jszip@3.10.1. The hosted desk has separate CDN pins.
VENDOR = {
    "pdf.min.mjs": "3a88402882cfa3e7e72c2c9b5149f52f0f88baf1c5b62aa11a41abdbc2072440",
    "pdf.worker.min.mjs": "1e64c8240e54735ec5913b37acd5134747799cb8c6bb3777c70adbc01232d2aa",
    "jszip.min.js": "acc7e41455a80765b5fd9c7ee1b8078a6d160bbbca455aeae854de65c947d59e",
}
NOTICES = {
    "LICENSES/PDFjs.txt": "0d542e0c8804e39aa7f37eb00da5a762149dc682d7829451287e11b938e94594",
    "LICENSES/JSZip.txt": "566c953c6090b1218ca6217dd7359d45dde46581968586dc607d59a78af6a9c4",
}
LICENSES = {"LICENSE", "LICENSES/0BSD.txt", *NOTICES}
ASSETS = {"schema/record.schema.json", "tex/tracked.sty", "page/desk.html", "page/claude.js", "page/local.js",
          *("page/vendor/" + name for name in VENDOR),
          "sample/main.tex", "sample/v1.pdf", "sample/v2.pdf", "sample/history.json"}
SOURCES = {name + ".py" for name in MODULES} | ASSETS


def archive_path(name, seen):
    path = PurePosixPath(name)
    if (not path.parts or path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name
            or path.as_posix() != name.rstrip("/") or path.as_posix().casefold() in seen):
        raise AssertionError(f"Unexpected or duplicate archive path {name!r}")
    seen.add(path.as_posix().casefold())
    return path


class Distribution(Installed):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.project = (ROOT / "pyproject.toml").read_bytes()
        cls.version, = re.findall(r'^version = "([^"]+)"$', cls.project.decode(), re.M)
        cls.stem = "papertracked-" + cls.version
        cls.info = cls.stem + ".dist-info/"

    def test_wheel_inventory_metadata_and_record(self):
        self.assertEqual(self.wheel.name, self.stem + "-py3-none-any.whl")
        seen, files = set(), {}
        with zipfile.ZipFile(self.wheel) as wheel:
            for member in wheel.infolist():
                path = archive_path(member.filename, seen)
                self.assertFalse(stat.S_ISLNK(member.external_attr >> 16), member.filename)
                if not member.is_dir():
                    files[path.as_posix()] = wheel.read(member)
        metadata = {"METADATA", "WHEEL", "RECORD", "entry_points.txt", *("licenses/" + n for n in LICENSES)}
        self.assertEqual(set(files), {"papertracked/" + s for s in SOURCES} | {self.info + n for n in metadata})
        for name in SOURCES:
            self.assertEqual(files["papertracked/" + name], (PACKAGE / name).read_bytes(), name)
        for name in LICENSES:
            self.assertEqual(files[self.info + "licenses/" + name], (ROOT / name).read_bytes(), name)
        self.assertEqual(files[self.info + "entry_points.txt"].strip(),
                         b"[console_scripts]\npapertracked = papertracked.cli:main")
        meta = BytesParser().parsebytes(files[self.info + "METADATA"])
        self.assertEqual((meta["Name"], meta["Version"], meta["Requires-Python"]), ("papertracked", self.version, ">=3.10"))
        self.assertEqual(meta["License-Expression"], "MIT AND 0BSD AND Apache-2.0")
        self.assertCountEqual(meta.get_all("License-File"), LICENSES)
        self.assertEqual(meta["Description-Content-Type"], "text/markdown")
        self.assertEqual(files[self.info + "METADATA"].split(b"\n\n", 1)[1], (ROOT / "docs/PYPI.md").read_bytes())
        self.assertEqual(meta["Summary"], re.search(rb'^description = "(.+)"$', self.project, re.M)[1].decode())
        self.assertIsNone(meta["Requires-Dist"])
        rows = list(csv.reader(io.StringIO(files[self.info + "RECORD"].decode())))
        self.assertCountEqual([row[0] for row in rows], files.keys())
        for name, digest, size in rows:
            if name == self.info + "RECORD":
                self.assertEqual((digest, size), ("", ""))
            else:
                value = base64.urlsafe_b64encode(hashlib.sha256(files[name]).digest()).decode().rstrip("=")
                self.assertEqual((digest, size), ("sha256=" + value, str(len(files[name]))), name)

    def test_local_javascript_and_notices_match_the_pinned_upstream_files(self):
        with zipfile.ZipFile(self.wheel) as wheel:
            for name, sha in VENDOR.items():
                raw = wheel.read("papertracked/page/vendor/" + name)
                self.assertEqual(hashlib.sha256(raw).hexdigest(), sha, name)
            for name, sha in NOTICES.items():
                raw = wheel.read(self.info + "licenses/" + name)
                self.assertEqual(hashlib.sha256(raw).hexdigest(), sha, name)

    def test_source_distribution_alone_rebuilds_the_same_wheel(self):
        self.assertEqual(self.sdist.name, self.stem + ".tar.gz")
        seen, files = set(), {}
        with tarfile.open(self.sdist, "r:gz") as archive:
            for entry in archive:
                path = archive_path(entry.name, seen)
                self.assertEqual(path.parts[0], self.stem)
                if not entry.isdir():
                    self.assertTrue(entry.isfile(), entry.name)
                    files[path.relative_to(self.stem).as_posix()] = archive.extractfile(entry).read()
        self.assertEqual(set(files), {*LICENSES, "docs/PYPI.md", "PKG-INFO", "pyproject.toml", "pyproject.toml.orig"}
                         | {"src/papertracked/" + name for name in SOURCES})
        for name in LICENSES | {"docs/PYPI.md"}:
            self.assertEqual(files[name], (ROOT / name).read_bytes(), name)
        self.assertEqual(files["pyproject.toml.orig"], self.project)
        with zipfile.ZipFile(self.wheel) as wheel:
            self.assertEqual(files["PKG-INFO"], wheel.read(self.info + "METADATA"))
        for name in SOURCES:
            self.assertEqual(files["src/papertracked/" + name], (PACKAGE / name).read_bytes(), name)
        source = self.cwd / "unpacked"
        for name, content in files.items():
            dest = source / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
        output = self.cwd / "rebuilt"
        build(source, output, self.env, "--wheel")
        rebuilt, = output.glob("*.whl")
        self.assertEqual(rebuilt.name, self.wheel.name)
        self.assertEqual(hashlib.sha256(rebuilt.read_bytes()).digest(), hashlib.sha256(self.wheel.read_bytes()).digest())

    def test_console_and_module_use_the_same_installed_engine(self):
        self.assertTrue(Path(shutil.which("papertracked", path=self.env["PATH"])).samefile(self.engine))
        for args in (["--version"], ["info"], ["--require-api", "2", "--host", "claude", "info", "--home", self.cwd]):
            with self.subTest(args=args):
                console = self.pt(*args)
                module = execute([self.python, "-I", "-B", "-m", "papertracked", *args], self.cwd, self.env)
                self.assertEqual(console.stdout, module.stdout)
                self.assertIn(self.version, console.stdout)
        code = ("import json, importlib.metadata, papertracked as p; "
                "print(json.dumps([str(p.PACKAGE_ROOT), p.__version__, importlib.metadata.version('papertracked'), p.API_VERSION]))")
        result = execute([self.python, "-I", "-B", "-c", code], self.cwd, self.env)
        folder, runtime, dist, api = json.loads(result.stdout)
        self.assertEqual((runtime, dist, api), (self.version, self.version, 2))
        self.assertTrue(Path(folder).resolve().is_relative_to(self.venv.resolve()), folder)
        for name in ASSETS:
            self.assertEqual((Path(folder) / name).read_bytes(), (PACKAGE / name).read_bytes(), name)

    def test_invalid_api_or_arguments_cannot_change_an_unconfigured_paper(self):
        before = {p.name: p.read_bytes() for p in self.paper.iterdir()}
        setup = ["setup", "--paper", self.paper, "--name", "heat", "--main", "main.tex",
                 "--build", "latexmk -pdf", "--commit-rounds", "no"]
        for args in (["--require-api", "1", "--host", "codex", *setup],
                     ["--require-api", "3", "--host", "codex", *setup],
                     ["--require-api", "0", "--host", "claude", *setup],
                     ["--host", "other", *setup], ["setup", "--paper", self.paper],
                     ["version", "--paper", self.paper], ["not-a-command"]):
            with self.subTest(args=args):
                result = self.pt(*args, expected=2)
                self.assertNotIn("Traceback", result.stderr)
                self.assertTrue(result.stderr.strip())
                self.assertEqual(set(self.paper.iterdir()), {self.paper / n for n in before})
                self.assertEqual({p.name: p.read_bytes() for p in self.paper.iterdir()}, before)

    def test_setup_defaults_to_local_and_either_host_can_stage_a_hosted_paper(self):
        self.register()
        settings = json.loads((self.paper / ".papertracked/paper.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["desk"]["kind"], "local")
        self.assertTrue(settings["desk"]["id"])
        self.assertEqual((self.paper / "tracked.sty").read_bytes(), (PACKAGE / "tex/tracked.sty").read_bytes())
        self.assertFalse((self.paper / ".papertracked/page.html").exists())
        self.assertEqual(json.loads(self.pt("status", "--paper", self.paper).stdout)["macros"], "current")
        self.pt("--host", "claude", "page", "--paper", self.paper, "--stage", expected=2)
        self.assertFalse((self.paper / ".papertracked/page.html").exists())
        self.paper = self.cwd / "hosted"
        self.paper.mkdir()
        shutil.copyfile(ROOT / "example/main.tex", self.paper / "main.tex")
        self.register("--require-api", "2", "--host", "codex", desk="hosted")
        settings = json.loads((self.paper / ".papertracked/paper.json").read_bytes())
        self.assertEqual((settings["record_format"], settings["desk"]), (2, {"kind": "hosted"}))
        staged = self.paper / ".papertracked/page.html"
        self.assertFalse(staged.exists())
        for caller in ("codex", "claude"):
            self.pt("--host", caller, "page", "--paper", self.paper, "--stage")
            self.assertIn("self.claude.use", staged.read_text(encoding="utf-8"))

    def test_installed_commands_cannot_publish_or_extend_conflicting_histories(self):
        host = ("--require-api", "2", "--host", "claude")
        self.register(*host, desk="hosted")
        other = self.cwd / "second copy"
        shutil.copytree(self.paper, other)
        for paper, phrase in ((self.paper, "heat conduction"), (other, "heat transfer")):
            edits = self.cwd / "edits.json"
            edits.write_text(json.dumps([{"file": "main.tex", "old": "this process", "new": phrase,
                                          "why": "Name the process."}]), encoding="utf-8")
            self.pt(*host, "apply", "--paper", paper, "--edits", edits)
            result = execute(["latexmk", "-pdf", "-interaction=nonstopmode", "main.tex"], paper, self.env, timeout=300)
            saved = self.pt(*host, "version", "--paper", paper, "--exit-code", str(result.returncode))
            self.assertEqual(json.loads(saved.stdout)["version"], "v1")
            self.assertEqual(json.loads(self.pt(*host, "status", "--paper", paper).stdout)["last_version"], "v1")
        directory = self.paper / ".papertracked/record"
        for operation in (other / ".papertracked/record").glob("*.jsonl"):
            self.assertFalse((directory / operation.name).exists())
            shutil.copyfile(operation, directory / operation.name)
        names = {p.stem for p in directory.glob("*.jsonl")}
        self.assertEqual(len(names), 4)

        def state():
            return {p.relative_to(self.paper): (p.stat().st_mtime_ns, p.read_bytes())
                    for p in self.paper.rglob("*") if p.is_file()}

        before = state()
        for command in (("status",), ("seed",), ("export",),
                        ("version", "--exit-code", "0")):
            with self.subTest(command=command):
                result = self.pt(*host, command[0], "--paper", self.paper, *command[1:], expected=2)
                self.assertEqual(result.stdout, "")
                for item in ("C1", "v1", *names):
                    self.assertIn(item, result.stderr)
                self.assertEqual(state(), before)
