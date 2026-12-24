"""Offline projection tests plus an independent check of a specific review directory.

The unit tests need no Git history. Only verify_candidate() takes an operator's
reviewed tree and uses read-only Git plumbing to check the reviewer's artifacts.
"""
import collections
import hashlib
import io
import json
import re
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import link_directory  # noqa: E402
from isolated import ROOT, build, environment  # noqa: E402
from papertracked import cli  # noqa: E402
from prepare_evals import EVALS, EXAMPLE  # noqa: E402
from test_distribution import LICENSES, SOURCES, archive_path  # noqa: E402

sys.path.insert(0, str(ROOT / "tools"))
import compose  # noqa: E402
import release  # noqa: E402

SKILLS = {"setup", "round", "finalize"}
COMMON = {"README.md", "LICENSE", *(f"skills/{name}/SKILL.md" for name in SKILLS)}
ICONS = {"claude": ".claude-plugin/icon.png", "codex": "assets/icon.png"}
ICON_SHA256 = "38fb0593a70bd66a96d4dfc04e2c8798d3403a1a59ceec14cb2538757ddc33c2"
PLUGINS = {
    "claude": COMMON | {".claude-plugin/plugin.json", "agents/writer.md", ICONS["claude"]},
    "codex": COMMON | {"plugin.json", ICONS["codex"]},
}
CATALOGS = {"claude": ".claude-plugin/marketplace.json", "codex": ".agents/plugins/marketplace.json"}
MANIFEST = "tools/public-files.txt"
TOOLS = {MANIFEST, "tools/compose.py", "tools/release.py", "tools/build_example.py", "tools/sample.tex"}
DOCUMENTS = {".gitattributes", ".gitignore", "CHANGELOG.md", "PRIVACY.md", "README.md", "docs/PYPI.md",
             "docs/record-format.md", "docs/media/decide.gif", "docs/media/export.gif", "docs/media/round.gif"}
TESTS = {
    "browser/drive.mjs", "browser/stub.js", "fixtures/tracked-v0.1.0.sty", "fixtures/tracked-v0.1.2.sty",
    "fixtures/tracked-v0.1.3.sty", "test_integrity.py",
    "browser_session.py", "desk_client.py", "fold_parity.js", "helpers.py", "isolated.py", "prepare_evals.py",
    "verify_marketplace.py", "verify_metadata.py",
    *(f"test_{name}.py" for name in ("apply", "authority", "boundaries", "build", "decide", "desk", "desk_browser",
                                     "distribution", "evals", "late_actions", "repair", "sharing",
                                     "events", "locate", "macros", "page", "page_browser", "paths", "record",
                                     "release", "setup", "tracked")),
}
# Independent inventory. An accidental addition to the publisher's list needs review.
PUBLIC = {
    *TOOLS, *LICENSES, *DOCUMENTS, *EVALS, *EXAMPLE, *CATALOGS.values(), "pyproject.toml",
    *(f"authoring/{name}.md" for name in SKILLS),
    *(f"src/papertracked/{name}" for name in SOURCES),
    *(f"plugins/{host}/{name}" for host, names in PLUGINS.items() for name in names),
    *(f"scripts/tests/{name}" for name in TESTS),
}


def file_map(folder):
    """Represent a regular-file tree, rejecting links, special files and path collisions."""
    root = folder.lstat()
    if not stat.S_ISDIR(root.st_mode) or getattr(root, "st_reparse_tag", 0) & 0x20000000:
        raise AssertionError(f"Expected an ordinary root directory at {folder}")
    files, seen = {}, set()
    for p in folder.rglob("*"):
        name = p.relative_to(folder).as_posix()
        archive_path(name, seen)
        info = p.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) & 0x20000000:
            raise AssertionError(f"Linked entry {name}")
        if stat.S_ISDIR(info.st_mode):
            if not any(p.iterdir()):
                raise AssertionError(f"Unexpected empty directory at {name}")
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o111:
            raise AssertionError(f"Unexpected file mode or link count at {name}")
        files[name] = p.read_bytes()
    return files


def check_plugin_assets(host, files):
    """Exclude only the reviewed PNG from the nonimage size limit."""
    if set(files) != PLUGINS[host]:
        raise AssertionError(f"Unexpected {host} plugin files: {sorted(set(files) ^ PLUGINS[host])}")
    path = ICONS[host]
    png = files[path]
    if not png.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") or len(png) < 33:
        raise AssertionError(f"Missing PNG header at {path}")
    width, height = struct.unpack_from(">II", png, 16)
    if not (512 <= width == height <= 2048 and len(png) < 2_000_000):
        raise AssertionError(f"Icon size outside the shared bounds at {path}")
    if width != 1254 or hashlib.sha256(png).hexdigest() != ICON_SHA256:
        raise AssertionError(f"Unexpected icon bytes at {path}")
    if sum(len(data) for name, data in files.items() if name != path) > 500 * 1024:
        raise AssertionError(f"{host} nonimage content exceeds 500 KiB")
    if host == "codex":
        interface = json.loads(files["plugin.json"])["extensions"]["com.openai"]["interface"]
        for key in ("logo", "composerIcon"):
            if interface.get(key) != "./" + path:
                raise AssertionError(f"Unexpected {key} path")


def check_portable_zip(path, folder):
    members, seen = {}, set()
    with zipfile.ZipFile(path) as archive:
        for entry in archive.infolist():
            name = archive_path(entry.filename, seen).as_posix()
            if entry.external_attr >> 16 != 0o100644 or entry.is_dir() or entry.flag_bits & 1:
                raise AssertionError(f"Unexpected ZIP member mode at {name}")
            members[name] = archive.read(entry)
    if set(members) != PLUGINS["codex"] or members != file_map(folder):
        raise AssertionError("Codex ZIP and portable plugin folder differ")
    check_plugin_assets("codex", members)


def git(folder, env, *args, data=b""):
    """Read Git objects or check a patch. Never write an index, object or working file."""
    return subprocess.run(["git", "--no-optional-locks", "-c", "core.autocrlf=false", *args], input=data,
                          cwd=folder, env=env, check=True, stdout=subprocess.PIPE, timeout=90).stdout


def git_tree(folder, names, env):
    """Ask native Git for object IDs. hash-object without -w does not save objects."""
    ordered = sorted(names)
    lines = "".join(name + "\n" for name in ordered).encode()
    hashes = git(folder, env, "hash-object", "--no-filters", "--stdin-paths", data=lines).decode().splitlines()
    if len(hashes) != len(ordered):
        raise AssertionError("Missing blob hashes")
    blobs = dict(zip(ordered, hashes))

    def walk(path):
        entries = []
        for p in path.iterdir():
            if p.is_dir():
                mode, key, oid = "40000", p.name + "/", walk(p)
            else:
                mode, key, oid = "100644", p.name, blobs[p.relative_to(folder).as_posix()]
            entries.append((key, f"{mode} {p.name}\0".encode() + bytes.fromhex(oid)))
        payload = b"".join(entry for _, entry in sorted(entries))
        return git(folder, env, "hash-object", "-t", "tree", "--stdin", data=payload).decode().strip()

    return walk(folder), blobs


def verify_candidate(review, parent, tree, revision=None):
    """Verify exact selected bytes, patch, both catalogs and reproducible archives in an isolated copy."""
    if not __debug__:
        raise ValueError("Run review checks without Python optimization.")
    assert re.fullmatch("[a-f0-9]{40}", parent) and re.fullmatch("[a-f0-9]{40}", tree)
    assert revision is None or re.fullmatch("[a-f0-9]{40}", revision)
    assert {p.name for p in review.iterdir()} == {"public", "dist", "inventory.json", "changes.patch"}
    report = json.loads((review / "inventory.json").read_bytes())
    assert (report["parent"], report["parent_tree"]) == (parent, tree)
    assert report["source"]["kind"] == ("revision" if revision else "working")
    assert report["source"]["revision"] == revision
    assert report["parent_binding"] in ("local", "external")
    public = review / "public"
    after = file_map(public)
    assert set(after) == PUBLIC, sorted(PUBLIC ^ set(after))
    assert after[MANIFEST].decode().splitlines() == sorted(PUBLIC)
    for host in PLUGINS:
        check_plugin_assets(host, file_map(public / "plugins" / host))
    with tempfile.TemporaryDirectory(prefix="pt-report-") as tmp:
        work = Path(tmp)
        env = environment(work / "profile")
        assert report["source"]["head"] == git(ROOT, env, "rev-parse", "HEAD").decode().strip()
        if report["parent_binding"] == "local":
            assert git(ROOT, env, "rev-parse", parent + "^{tree}").decode().strip() == tree
        for name, value in after.items():
            expected = git(ROOT, env, "show", revision + ":" + name) if revision else (ROOT / name).read_bytes()
            assert value == expected, name
        baseline = work / "base"
        baseline.mkdir()
        stream = git(ROOT, env, "archive", "--format=tar", tree)
        seen = set()
        with tarfile.open(mode="r:", fileobj=io.BytesIO(stream)) as archive:
            for entry in archive:
                name = archive_path(entry.name, seen).as_posix()
                if entry.isdir():
                    continue
                assert entry.isfile() and not entry.mode & 0o111, name
                target = baseline / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.extractfile(entry).read())
        before = file_map(baseline)
        prior, old = git_tree(baseline, before, env)
        current, new = git_tree(public, after, env)
        assert prior == tree and current == report["tree"], (prior, current)
        rows = {item["path"]: item for item in report["files"]}
        assert len(rows) == len(report["files"]) and set(rows) == set(old) | set(new)
        for name, item in rows.items():
            change = ("added" if name not in old else "deleted" if name not in new else
                      "unchanged" if old[name] == new[name] else "modified")
            assert item["mode"] == "100644" and item["status"] == change, name
            assert item.get("previous") == old.get(name) and item.get("blob") == new.get(name), name
            if name in after:
                assert item["bytes"] == len(after[name]), name
                assert item["sha256"] == hashlib.sha256(after[name]).hexdigest(), name
        delta = (review / "changes.patch").read_bytes()
        assert hashlib.sha256(delta).hexdigest() == report["patch_sha256"]
        touched = {token.decode().split("/", 1)[1] for line in delta.splitlines()
                   if line.startswith(b"diff --git ") for token in line.split()[2:]}
        assert touched == {name for name in rows if new.get(name) != old.get(name)}
        git(baseline, env, "apply", "--check", "--binary", "-p1", data=delta)
        git(public, env, "apply", "--check", "--reverse", "--binary", "-p1", data=delta)
        dist = review / "dist"
        archives = file_map(dist)
        check_portable_zip(dist / "papertracked-codex.zip", public / "plugins/codex")
        version, = re.findall(rb'^version = "([^"]+)"$', after["pyproject.toml"], re.M)
        stem = "papertracked-" + version.decode()
        distributions = {stem + "-py3-none-any.whl", stem + ".tar.gz"}
        assert set(archives) == set(report["artifacts"]) == distributions | {"papertracked-codex.zip"}
        for name, data in archives.items():
            assert report["artifacts"][name] == {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
        # Exercise the selected source with all private siblings absent.
        source = work / "source"
        shutil.copytree(public, source)
        build(source, work / "rebuilt", env)
        rebuilt = file_map(work / "rebuilt")
        # uv owns the scratch directory and writes its own one-byte ignore file there.
        expected_build = {name: archives[name] for name in distributions}
        expected_build[".gitignore"] = b"*"
        assert set(rebuilt) == set(expected_build), sorted(set(rebuilt) ^ set(expected_build))
        for name, data in expected_build.items():
            assert rebuilt[name] == data, name
        assert file_map(source) == file_map(public) == after and file_map(baseline) == before
    print("Verified", len(after), "files", current, dict(collections.Counter(r["status"] for r in rows.values())))
    print("Both patch directions and three archive hashes verified. Parent binding:", report["parent_binding"])


class ReleaseSafety(unittest.TestCase):
    def test_public_file_list_is_exact_and_portable(self):
        lines = (ROOT / MANIFEST).read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines, sorted(PUBLIC))
        self.assertEqual(len(lines), len({name.casefold() for name in lines}))
        self.assertEqual(list(release.paths(lines)), lines)

    def test_no_parent_escapes_git_state_or_path_aliases(self):
        for name in ("", "../lost", "/outside", "./alias", "a/../b", "a//b", "a\\b", "C:/review",
                     "one/.git/config", ".GIT/config", "branch./review", "a:b", "entry/"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                list(release.paths([name]))
        for alias in ("one.md", "ONE.md"):
            with self.assertRaises(ValueError):
                list(release.paths(["one.md", alias]))

    def test_unlisted_drafts_are_excluded_and_a_selected_hard_link_is_refused(self):
        with tempfile.TemporaryDirectory(prefix="pt-select-") as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            for name in ("tools/compose.py", "tools/release.py"):
                shutil.copyfile(ROOT / name, root / name)
            selection = ["README.md", "tools/compose.py", MANIFEST, "tools/release.py"]
            (root / MANIFEST).write_text("\n".join(selection) + "\n", encoding="utf-8")
            draft = root / "unrelated-notes.md"
            draft.write_bytes(b"Private synthetic content")
            readme = root / "README.md"
            readme.write_bytes(b"Public synthetic content")
            with patch.object(release, "ROOT", root):
                self.assertEqual(release.selected(None), {n: (root / n).read_bytes() for n in selection})
                readme.unlink()
                readme.hardlink_to(draft)
                with self.assertRaises(ValueError):
                    release.selected(None)
                self.assertEqual(draft.read_bytes(), b"Private synthetic content")

    def test_malformed_host_sections_cannot_publish_partial_skills(self):
        for source in ("<!-- claude -->\ntext", "<!-- end -->\n", "<!-- other -->\n",
                       "<!-- codex -->\n<!-- claude -->\n<!-- end -->\n<!-- end -->"):
            for host in PLUGINS:
                with self.subTest(source=source, host=host), self.assertRaises(ValueError):
                    compose.render(source, host, "---\nname: writer\n---\nWriter body")

    def test_only_the_complete_reviewed_tree_can_leave_the_build(self):
        files = {"README.md": b"Review\n", "plugins/codex/plugin.json": b"{}\n"}
        for change in ("extra", "extra directory", "missing", "different", "hard link", "linked folder", "linked root"):
            with self.subTest(change=change), tempfile.TemporaryDirectory(prefix="pt-materialize-") as tmp:
                work = Path(tmp)
                source = work / "public"
                release.materialize(source, files)
                release.check_materialized(source, files)
                manifest = source / "plugins/codex/plugin.json"
                other = work / "other"
                if change == "extra":
                    (manifest.parent / ".private").write_bytes(b"synthetic draft")
                elif change == "extra directory":
                    (source / "empty").mkdir()
                elif change == "missing":
                    manifest.unlink()
                elif change == "different":
                    manifest.write_bytes(b"[]\n")
                elif change == "hard link":
                    other.hardlink_to(manifest)
                else:
                    target = source if change == "linked root" else manifest.parent
                    target.rename(other)
                    link_directory(target, other)
                with self.assertRaises(ValueError):
                    release.check_materialized(source, files)
                if change in ("extra directory", "linked folder", "linked root", "hard link"):
                    with self.assertRaises(AssertionError):
                        file_map(source)

    def test_shared_revision_rules_and_the_complete_writer_arrive_at_the_right_host(self):
        writer = (ROOT / "plugins/claude/agents/writer.md").read_text(encoding="utf-8")
        body = re.split(r"^---\s*$", writer, maxsplit=2, flags=re.M)[2].strip()
        self.assertTrue(body)
        quoted = "\n".join("> " + line if line else ">" for line in body.split("\n"))
        for host in PLUGINS:
            for name in SKILLS:
                with self.subTest(host=host, name=name):
                    source = (ROOT / f"authoring/{name}.md").read_text(encoding="utf-8")
                    # Check each contiguous block independently of compose.render.
                    sections = re.compile(r"^<!-- (claude|codex) -->\n(.*?)^<!-- end -->\n?", re.M | re.S)
                    text = sections.sub(lambda m: m[2] if m[1] == host else "", source)
                    inline = (host, name) == ("codex", "round")
                    self.assertEqual(text.count("<!-- writer -->"), int(inline))
                    expected = text.replace("<!-- writer -->", quoted).replace("{{host}}", host).rstrip() + "\n"
                    path = ROOT / f"plugins/{host}/skills/{name}/SKILL.md"
                    self.assertEqual(path.read_bytes(), expected.encode("utf-8"))
                    self.assertNotIn("<!--", expected)
                    self.assertNotIn("{{host}}", expected)
                    self.assertNotIn("scripts/pt.py", expected)
                    self.assertIn("papertracked --require-api 2 --host " + host, expected)
                    if host == "codex":
                        self.assertNotIn("CLAUDE_PLUGIN_ROOT", expected)
                        self.assertNotIn("user_config.", expected)
                    self.assertEqual(expected.count(quoted), int(inline))
                    self.assertNotIn(body, expected)
                    if name == "round":
                        step = expected.split("\n## 5. Answer each note\n")[1].split("\n## 6. Write the edits\n")[0]
                        if inline:
                            self.assertIn("Use the writer procedure at the end of this skill for one note at a time.", step)
                            self.assertNotIn("paper-tracked:writer", expected)
                            section = "\n## Writer procedure for one note\n\n"
                            self.assertEqual(expected.count(section), 1)
                            self.assertTrue(expected.endswith(section + "Apply these instructions to a single rewrite. "
                                            "The JSON result is the input to steps 6 and 9. Finish the round before "
                                            "reporting to the author.\n\n" + quoted + "\n"))
                        else:
                            self.assertIn("Dispatch the agent `paper-tracked:writer`, one dispatch per note", step)

    def test_each_plugin_uses_the_installed_interface_and_an_explicit_desk_on_setup(self):
        parser = cli.parser()
        for host in PLUGINS:
            for skill in SKILLS:
                with self.subTest(host=host, skill=skill):
                    text = (ROOT / f"plugins/{host}/skills/{skill}/SKILL.md").read_text(encoding="utf-8")
                    prefix, = re.findall(r"\x60PT\x60 stands for \x60(papertracked [^\x60\n]+)\x60", text)
                    self.assertEqual(prefix, "papertracked --require-api 2 --host " + host)
                    commands = re.findall(r"(?:^ *|(?<=\x60))(PT [^\x60\n]+)", text, re.M)
                    self.assertEqual(len(commands), text.count("PT "))
                    self.assertNotIn("--build-id", text)
                    self.assertNotIn("build-check", text)
                    names = []
                    for line in commands:
                        tokens = shlex.split(line.replace("<status>", "17").replace("<sha256>", "1" * 64)
                                             .replace("<approval>", "2" * 64))
                        command = shlex.split(prefix)[1:] + tokens[1:]
                        args = parser.parse_args(command)
                        names.append(args.command)
                        self.assertEqual((args.host, args.require_api, args.command), (host, 2, tokens[1]))
                        if args.command in {"finish-upgrade", "version"}:
                            self.assertEqual(args.exit_code, 17)
                        if args.command == "setup":
                            self.assertEqual((args.desk, args.commit_rounds), ("local", "no"))
                            for desk in ("hosted", "local"):
                                for git in ("yes", "no"):
                                    example = command.copy()
                                    example[example.index("--desk") + 1] = desk
                                    example[example.index("--commit-rounds") + 1] = git
                                    actual = parser.parse_args(example)
                                    self.assertEqual((actual.desk, actual.commit_rounds), (desk, git))
                        if args.command in {"inbox", "fold"}:
                            self.assertEqual((args.notes, args.decisions), ("W/notes.json", "W/decisions.json"))
                        if args.command == "acknowledge":
                            self.assertTrue(args.event and args.target and args.by)
                        if args.command == "repair" and args.approve:
                            self.assertTrue(args.choices and args.by)
                        if args.command == "desk":
                            self.assertTrue(args.open)
                    self.assertEqual(names[0], "info")
                    self.assertTrue({"status", "version"}.issubset(names))
                    if skill == "setup":
                        self.assertEqual(names.count("setup"), 1)
                        self.assertIn("choice of `local` or `hosted`", text)
                    else:
                        self.assertTrue({"prepare", "check", "inbox", "drain", "fold", "decide"}.issubset(names))
                        self.assertIn("late_actions", text)
                    if skill == "round":
                        self.assertTrue({"repair", "acknowledge", "desk", "seed", "page", "intake", "apply"}.issubset(names))
                    else:
                        self.assertIn("Before writing in Setup, Round or Finalize", text)
                        self.assertIn("round/SKILL.md", text)

    def test_reviewed_git_protocol_and_test_prerequisites_are_distributed(self):
        for host in PLUGINS:
            text = (ROOT / f"plugins/{host}/skills/round/SKILL.md").read_text(encoding="utf-8")
            steps = ("git remote get-url --push --all <remote>", "git fetch --no-tags --no-recurse-submodules <remote>",
                     "git ls-remote --exit-code --refs <remote> <destination-ref>",
                     "git rev-list --left-right --count HEAD...<tracking-ref>", "0 0", "git pull --ff-only",
                     "## 10. Build, record and share", "PT version --paper", "**One commit when Git is enabled.**",
                     "tracked.sty", ".papertracked/paper.json", ".papertracked/.gitignore", ".papertracked/style.md",
                     "git --literal-pathspecs add --", "git commit", "**A separate push.**", "compare the desk again",
                     "1 0", "git rev-list --parents <tracking-ref>..HEAD", "Ask for approval for this push alone.",
                     "git push --no-follow-tags --recurse-submodules=no <remote> <approved-full-id>:<destination-ref>",
                     "Verify the exact branch and revision")
            position = 0
            for step in steps:
                self.assertGreaterEqual(text.find(step, position), position, (host, step))
                position = text.index(step, position) + len(step)
            self.assertNotRegex(text, r"git (?:push (?:--force|-f)\b|add (?:\.|-A\b|--all\b)|(?:reset|rebase|stash)\b)")
        development = (ROOT / "README.md").read_text(encoding="utf-8").split("## Development\n", 1)[1]
        for name in ("latexmk", "pdflatex", "xelatex", "latex", "dvipdfmx", "bibtex", "lualatex", "biber",
                     "pdftotext", "pdftoppm", "pdfinfo", "git", "node", "Bash", "Chromium"):
            self.assertIn(name, development)
        self.assertIn("One record test and four file selection tests", development)
        self.assertIn("temporary commits and clones", development)

    def test_catalogs_both_select_only_the_small_intended_plugin(self):
        version, = re.findall(r'^version = "([^"]+)"$', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M)
        for host, names in PLUGINS.items():
            with self.subTest(host=host):
                folder = ROOT / "plugins" / host
                files = file_map(folder)
                self.assertEqual(set(files), names)
                check_plugin_assets(host, files)
                self.assertEqual(files["LICENSE"], (ROOT / "LICENSE").read_bytes())
                catalog = json.loads((ROOT / CATALOGS[host]).read_bytes())
                self.assertEqual(catalog["name"], "paper-tracked")
                entry, = catalog["plugins"]
                manifest = json.loads(files["plugin.json" if host == "codex" else ".claude-plugin/plugin.json"])
                self.assertEqual((entry["name"], manifest["name"]), ("paper-tracked", "paper-tracked"))
                self.assertEqual(manifest["version"], version)
                self.assertFalse({"mcpServers", "hooks", "apps"}.intersection(manifest))
                if host == "claude":
                    self.assertEqual(entry["source"], "./plugins/claude")
                    self.assertIn("home_dir", manifest["userConfig"])
                    self.assertIn("license", manifest)
                    prose = re.sub(r"```.*?```", "", files["README.md"].decode(), flags=re.S)
                    self.assertGreaterEqual(len(re.findall(r"\b[A-Za-z]+\b", prose)), 40)
                else:
                    self.assertEqual(entry["source"], {"source": "local", "path": "./plugins/codex"})
                    self.assertEqual(manifest["$schema"], "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json")
                    self.assertEqual(entry["policy"], {"installation": "AVAILABLE", "authentication": "ON_INSTALL"})
                    extension = manifest["extensions"]["com.openai"]
                    self.assertIs(extension["requires_local_executor"], True)
                    self.assertEqual(extension["interface"]["capabilities"], ["Read", "Write"])
                    self.assertNotIn("userConfig", manifest)

    def test_only_the_exact_shared_icon_is_exempt_from_the_nonimage_limit(self):
        shared = (ROOT / "plugins/claude" / ICONS["claude"]).read_bytes()
        for host, path in ICONS.items():
            with self.subTest(host=host):
                files = file_map(ROOT / "plugins" / host)
                self.assertEqual(files[path], shared)
                padding = 500 * 1024 - sum(len(b) for n, b in files.items() if n != path)
                self.assertGreaterEqual(padding, 0)
                files["README.md"] += b"x" * padding
                check_plugin_assets(host, files)
                with self.assertRaisesRegex(AssertionError, "nonimage"):
                    check_plugin_assets(host, {**files, "README.md": files["README.md"] + b"x"})
                with self.assertRaisesRegex(AssertionError, "icon bytes"):
                    check_plugin_assets(host, {**files, path: shared[:-1] + bytes([shared[-1] ^ 1])})
                with self.assertRaisesRegex(AssertionError, "Icon size"):
                    check_plugin_assets(host, {**files, path: shared[:16] + struct.pack(">I", 512) + shared[20:]})
                with self.assertRaisesRegex(AssertionError, "plugin files"):
                    check_plugin_assets(host, {**files, "extra.png": shared})
        files = file_map(ROOT / "plugins/codex")
        for key in ("logo", "composerIcon"):
            manifest = json.loads(files["plugin.json"])
            manifest["extensions"]["com.openai"]["interface"][key] = "../assets/icon.png"
            with self.subTest(key=key), self.assertRaisesRegex(AssertionError, key):
                check_plugin_assets("codex", {**files, "plugin.json": json.dumps(manifest).encode()})

    def test_stale_composed_skill_blocks_the_build_before_any_artifact(self):
        with tempfile.TemporaryDirectory(prefix="pt-compose-") as tmp:
            work = Path(tmp)
            source = work / "source"
            for name in PUBLIC:
                if name.startswith(("authoring/", "plugins/")):
                    output = source / name
                    output.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(ROOT / name, output)
            path = source / "plugins/codex/skills/round/SKILL.md"
            path.write_bytes(path.read_bytes() + b"Obsolete instruction.\n")
            with self.assertRaisesRegex(ValueError, "skill"):
                release.build(source, work / "build", work / "dist", file_map(source))
            self.assertFalse((work / "dist").exists())
