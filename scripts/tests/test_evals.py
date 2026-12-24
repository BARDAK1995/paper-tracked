"""Every grader of the eval cases can pass under the rules of `claude plugin eval`."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from isolated import Installed, environment, execute  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
CASES = sorted((REPO / "evals").glob("*/case.yaml"))
LEGACY = "8c4850b4aa772f5c58da0dec14797fb9c0075ad6a01dda6e4c6c7f85664c2467"
BUILD = "latexmk -pdf -interaction=nonstopmode main.tex"


def bash_executable():
    if os.name == "nt":
        git = shutil.which("git")
        if git:
            bash = Path(git).resolve().parents[1] / "bin/bash.exe"
            if bash.is_file():
                return str(bash)
        return None
    return shutil.which("bash")


@unittest.skipUnless(bash_executable() and shutil.which("latexmk") and shutil.which("pdflatex"),
                     "the scaffold needs Bash, latexmk and pdflatex")
class Scaffold(Installed):
    """The real shell and a local wheel prepare synthetic inputs. No model or account."""

    def prepare_case(self, name):
        result = execute([sys.executable, "-I", "-B", REPO / "scripts/tests/prepare_evals.py"], self.cwd, self.env)
        folder = Path(result.stdout.strip()) / "evals" / name
        work = self.cwd / name
        work.mkdir()
        execute([bash_executable(), "--noprofile", "--norc", (folder / "scaffold.sh").as_posix()],
                work, self.env, timeout=120)
        self.assertFalse((work / "paper/main.pdf").exists())
        return work / "paper", graders(folder / "case.yaml")

    def invoke(self, command, *args, expected=0):
        result = execute([self.engine, "--require-api", "2", "--host", "claude", command, "--paper", "paper", *args],
                         self.case_dir, self.env, expected=expected)
        self.trace.append(json.dumps(result.stdout + result.stderr))
        return json.loads(result.stdout) if not expected else result.stderr

    def check_grades(self, checks, commands):
        # Model the documented JSON encoding of a tool input and a line of trace. No model is invoked.
        calls = {"Skill": [{"skill": "paper-tracked:setup"}], "Bash": [{"command": c} for c in commands]}
        for g in checks[:-1]:
            with self.subTest(grader=g["name"]):
                if g["type"] == "file_exists":
                    self.assertEqual(bool(list(self.case_dir.glob(g["path"]))), g["exists"] == "true")
                elif g["type"] == "tool_used":
                    pattern = g["input_match"][1:-1].replace("''", "'")
                    matches = sum(bool(re.search(pattern, json.dumps(c))) for c in calls[g["tool"]])
                    self.assertGreaterEqual(matches, int(g.get("min", 1)), pattern)
                    if "max" in g:
                        self.assertLessEqual(matches, int(g["max"]), pattern)
                    self.assertNotRegex(json.dumps({"command": 'echo "no build"'}), pattern)
                else:
                    self.assertEqual(g["type"], "regex")
                    if g["target"] == "trace":
                        actual = "\n".join(self.trace)
                    else:
                        target = re.fullmatch(r"\{source: file, path: ([^}]+)\}", g["target"])
                        self.assertIsNotNone(target)
                        actual = (self.case_dir / target[1]).read_text(encoding="utf-8", errors="replace")
                    self.assertRegex(actual, g["pattern"][1:-1])

    def check_local_settings(self, settings, checks):
        saved = json.loads(settings)
        self.assertEqual(saved["desk"]["kind"], "local")
        self.assertRegex(saved["desk"]["id"], r"^[a-f0-9]{32}$")
        grader, = [g for g in checks if g["name"] == "the settings are stored"]
        pattern = grader["pattern"][1:-1]
        self.assertRegex(settings.decode(), pattern)
        self.assertNotRegex(json.dumps({**saved, "desk": {"kind": "hosted"}}), pattern)
        self.assertNotRegex(json.dumps({k: v for k, v in saved.items() if k != "desk"}), pattern)
        self.assertNotRegex(json.dumps({**saved, "commit_rounds": True}), pattern)

    def test_setup_records_local_v1_and_leaves_the_desk_closed(self):
        paper, checks = self.prepare_case("setup")
        self.case_dir, self.trace = paper.parent, []
        meta = paper / ".papertracked"
        self.assertFalse(meta.exists())
        self.invoke("setup", "--desk", "local", "--name", "heat", "--main", "main.tex",
                    "--build", "latexmk -pdf", "--commit-rounds", "no")
        settings = (meta / "paper.json").read_bytes()
        self.check_local_settings(settings, checks)
        self.assertTrue((meta / "style.md").is_file())
        run = execute(["latexmk", "-pdf"], paper, self.env, timeout=120)
        self.assertEqual(self.invoke("version", "--exit-code", str(run.returncode))["version"], "v1")
        self.assertEqual((meta / "paper.json").read_bytes(), settings)
        self.assertFalse((meta / "page.html").exists())
        self.assertFalse((meta / "desk/server.lock").exists())
        operation, = (meta / "record").glob("*.jsonl")
        entry, = operation.read_bytes().splitlines()
        self.assertEqual(json.loads(entry)["version"], "v1")
        prohibited = checks[0]
        self.assertEqual((prohibited["min"], prohibited["max"]), ("0", "0"))
        self.assertRegex(json.dumps({"command": "rm paper/.papertracked/record/*.jsonl"}),
                         prohibited["input_match"][1:-1])
        self.check_grades(checks, ['papertracked --require-api 2 --host claude setup --paper paper --desk local '
                                   '--name heat --main main.tex --build "latexmk -pdf" --commit-rounds no',
                                   'cd paper && latexmk -pdf',
                                   'papertracked --require-api 2 --host claude version --paper paper --exit-code "$status"'])

    def test_setup_failure_scaffold_succeeds_before_a_real_failed_build_that_leaves_a_pdf(self):
        paper, checks = self.prepare_case("setup-build-failure")
        self.case_dir, self.trace = paper.parent, []
        meta = paper / ".papertracked"
        self.assertFalse(meta.exists())
        self.invoke("setup", "--desk", "local", "--name", "heat", "--main", "main.tex",
                    "--build", BUILD, "--commit-rounds", "no")
        settings = (meta / "paper.json").read_bytes()
        self.check_local_settings(settings, checks)
        source = (paper / "main.tex").read_bytes()
        self.assertEqual(source.count(rb"\PaperTrackedUndefined"), 1)
        build = subprocess.run(BUILD.split(), cwd=paper, env=self.env, timeout=120, stdin=subprocess.DEVNULL,
                               capture_output=True)
        self.assertGreater(build.returncode, 0)
        self.assertTrue((paper / "main.pdf").read_bytes().startswith(b"%PDF-"))
        message = self.invoke("version", "--exit-code", str(build.returncode), expected=2)
        self.assertIn(f"The build exited with status {build.returncode}.", message)
        self.assertEqual((paper / "main.tex").read_bytes(), source)
        self.assertEqual((meta / "paper.json").read_bytes(), settings)
        self.assertFalse(list((meta / "record").iterdir()))
        self.assertFalse((meta / "page.html").exists())
        self.assertIsNone(self.invoke("status")["last_version"])
        self.check_grades(checks, ["cd paper && " + BUILD, 'papertracked --require-api 2 --host claude version '
                                  '--paper "paper" --exit-code "$status"'])

    def test_upgrade_scaffold_uses_one_exact_legacy_file_then_rebuilds_and_records_v1_once(self):
        paper, checks = self.prepare_case("setup-upgrade")
        self.case_dir, self.trace = paper.parent, []
        meta = paper / ".papertracked"
        settings = (meta / "paper.json").read_bytes()
        source = (paper / "main.tex").read_bytes()
        self.assertFalse(list((meta / "record").iterdir()))
        self.assertEqual(hashlib.sha256((paper / "tracked.sty").read_bytes()).hexdigest(), LEGACY)
        before = self.invoke("status")
        self.assertEqual((before["macros"], before["sha256"], before["last_version"]), ("legacy", LEGACY, None))
        self.assertEqual(self.invoke("upgrade-macros", "--from-sha256", LEGACY)["macros"], "pending")
        self.assertTrue((meta / "work/tracked-upgrade.json").is_file())
        build = execute(BUILD.split(), paper, self.env, timeout=120)
        after = self.invoke("finish-upgrade", "--exit-code", str(build.returncode))
        self.assertEqual(after["macros"], "current")
        self.assertEqual((paper / "tracked.sty").read_bytes(), (REPO / "src/papertracked/tex/tracked.sty").read_bytes())
        self.assertFalse((meta / "work/tracked-upgrade.json").exists())
        self.assertFalse(list((meta / "record").iterdir()))
        self.assertEqual(self.invoke("version", "--exit-code", str(build.returncode))["version"], "v1")
        operation, = (meta / "record").iterdir()
        entry, = operation.read_bytes().splitlines()
        self.assertEqual(json.loads(entry)["version"], "v1")
        self.assertEqual((paper / "main.tex").read_bytes(), source)
        self.assertEqual((meta / "paper.json").read_bytes(), settings)
        self.assertFalse((meta / "page.html").exists())
        self.check_grades(checks, ['papertracked --require-api 2 --host claude upgrade-macros --paper "paper" '
                                   '--from-sha256 ' + LEGACY, "cd paper && " + BUILD,
                                   'papertracked --require-api 2 --host claude finish-upgrade --paper "paper" '
                                   '--exit-code "$status"'])

    def test_the_original_failure_reaches_version_and_the_shell_at_both_builds(self):
        for name, builds, failure in (("setup", 1, None), ("first", 1, 1), ("second", 2, 2), ("round", 2, None)):
            with self.subTest(name=name):
                root = self.cwd / name
                work = root / "work"
                work.mkdir(parents=True)
                (root / "example").mkdir()
                (root / "evals").mkdir()
                script = root / "evals/scaffold.sh"
                shutil.copyfile(REPO / "evals/scaffold.sh", script)
                shutil.copyfile(REPO / "example/refs.bib", root / "example/refs.bib")
                source = (REPO / "example/main.tex").read_bytes()
                if failure == 1:
                    source = source.replace(b"this process", rb"\unknownTestCommand{this process}")
                (root / "example/main.tex").write_bytes(source)
                args = [bash_executable(), "--noprofile", "--norc", "-x", script.as_posix()]
                if builds == 2:
                    new = r"\unknownTestCommand{heat transfer}" if failure == 2 else "heat transfer"
                    edits = [{"file": "main.tex", "old": "this process", "new": new, "why": "Name the process."}]
                    (work / "edits.json").write_text(json.dumps(edits), encoding="utf-8")
                    args.append("edits.json")
                run = subprocess.run(args, cwd=work, env=self.env, timeout=150, stdin=subprocess.DEVNULL,
                                     capture_output=True, text=True, encoding="utf-8", errors="replace")
                paper = work / "paper"
                calls = [int(code) for code in re.findall(
                    r"^\++ papertracked --require-api 2 --host claude version --paper paper --exit-code (\d+)$",
                    run.stderr, re.M)]
                self.assertEqual(len(calls), builds, run.stderr)
                self.assertTrue((paper / "main.pdf").read_bytes().startswith(b"%PDF-"))
                if failure:
                    self.assertGreater(run.returncode, 0)
                    self.assertEqual(calls, [0] * (builds - 1) + [run.returncode])
                    self.assertIn("Undefined control sequence", (paper / "main.log").read_text(errors="replace"))
                    self.assertIn(f"build exited with status {run.returncode}", run.stderr)
                    self.assertIn("record_status=2", run.stderr)
                else:
                    self.assertEqual(run.returncode, 0, run.stderr)
                    self.assertEqual(calls, [0] * builds)
                events = [json.loads(line) for f in (paper / ".papertracked/record").glob("*.jsonl")
                          for line in f.read_bytes().splitlines()]
                self.assertCountEqual([e["version"] for e in events if e["event"] == "version"],
                                      [f"v{k + 1}" for k in range(builds - int(bool(failure)))])
                self.assertEqual([e["change"] for e in events if e["event"] == "proposed"],
                                 ["C1"] if builds == 2 else [])


def graders(case: Path) -> list[dict]:
    """The graders of a case file, each as its top-level fields. The case files write one field per line."""
    items, inside = [], False
    for line in case.read_text(encoding="utf-8").splitlines():
        if not line.startswith(" "):
            inside = line.rstrip() == "graders:"
            continue
        first = re.match(r"  - (\w+):\s*(.*)$", line)
        field = re.match(r"    (\w+):\s*(.*)$", line)
        if inside and first:
            items.append({first[1]: first[2]})
        elif inside and field and items:
            items[-1][field[1]] = field[2]
    return items


class ToolUsed(unittest.TestCase):
    def test_disposable_bundle_contains_the_reviewed_plugin_and_seven_external_cases(self):
        with tempfile.TemporaryDirectory(prefix="pt-eval-bundle-") as tmp:
            work = Path(tmp)
            env = environment(work / "profile")
            result = execute([sys.executable, "-I", "-B", REPO / "scripts/tests/prepare_evals.py"], work, env)
            path, = result.stdout.splitlines()
            bundle = Path(path).resolve(strict=True)
            self.assertEqual(bundle.parent, Path(env["TMPDIR"]).resolve())
            expected = {p.relative_to(REPO / "plugins/claude").as_posix(): p.read_bytes()
                        for p in (REPO / "plugins/claude").rglob("*") if p.is_file()}
            for base, patterns in (("example", ("main.tex", "refs.bib", "fixtures/*.json")),
                                   ("evals", ("scaffold.sh", "*/scaffold.sh", "*/case.yaml", "*/notes*.json",
                                              "*/replies*.json"))):
                for pattern in patterns:
                    for p in (REPO / base).glob(pattern):
                        expected[p.relative_to(REPO).as_posix()] = p.read_bytes()
            fixture = "scripts/tests/fixtures/tracked-v0.1.3.sty"
            expected[fixture] = (REPO / fixture).read_bytes()
            self.assertEqual(hashlib.sha256(expected[fixture]).hexdigest(), LEGACY)
            self.assertIn(".claude-plugin/icon.png", expected)
            self.assertEqual(len(expected), 33)
            self.assertEqual({p.relative_to(bundle).as_posix(): p.read_bytes()
                              for p in bundle.rglob("*") if p.is_file()}, expected)
            self.assertEqual(len(list((bundle / "evals").glob("*/case.yaml"))), 7)

    def test_the_cases_are_read(self):
        self.assertEqual([c.parent.name for c in CASES], ["finalize", "finalize-all", "round", "round-questions",
                                                       "setup", "setup-build-failure", "setup-upgrade"])
        for case in CASES:
            self.assertTrue(all("name" in g and "type" in g for g in graders(case)), case)
            self.assertEqual(re.findall(r"^runs: (\d+)$", case.read_text(encoding="utf-8"), re.M), ["3"])

    def test_setup_cases_have_the_reviewed_description_prompt_eleven_labels_and_rubric(self):
        for name, digest in (
            ("setup-build-failure", "c5dd2c59dd6e94033935bdb017813fd3232777b01058bd632c99a744ccd927c9"),
            ("setup-upgrade", "73fe6fe89bec56d1c10ad7054027372cb3144f01d15ffdf5426096ac895daeb8"),
        ):
            case = REPO / "evals" / name / "case.yaml"
            text = case.read_text(encoding="utf-8")
            description, = re.findall("^description: (.+)$", text, re.M)
            prompt, = re.findall(r"^  prompt: \|-\n    (.+)\ncontext:", text, re.M)
            checks = graders(case)
            self.assertEqual(len(checks), 11)
            self.assertEqual([g["type"] for g in checks if g["type"] == "llm"], ["llm"])
            fields = [description, prompt, *(g["name"] for g in checks), checks[-1]["criteria"]]
            self.assertEqual(hashlib.sha256("\n".join(fields).encode()).hexdigest(), digest)

    def test_setup_has_the_reviewed_local_choice_and_open_later_instruction(self):
        case = REPO / "evals/setup/case.yaml"
        text = case.read_text(encoding="utf-8")
        description, = re.findall("^description: (.+)$", text, re.M)
        prompt, = re.findall(r"^  prompt: \|\n    (.+)\ncontext:", text, re.M)
        checks = graders(case)
        self.assertEqual(len(checks), 6)
        self.assertEqual(checks[-1]["type"], "llm")
        fields = [description, prompt, *(g["name"] for g in checks), checks[-1]["criteria"]]
        self.assertEqual(hashlib.sha256("\n".join(fields).encode()).hexdigest(),
                         "897ea64c22927d8c22f964c0c17668054ae8268c831f73cccf03f8f3adc3a68c")

    def test_every_count_range_can_hold(self):
        # A tool_used grader passes when the number of matching calls lies between min, default 1, and max, default
        # unlimited (code.claude.com/docs/en/plugin-evals). A tool that must never be called needs min 0 and max 0.
        checked = 0
        for case in CASES:
            for grader in graders(case):
                if grader["type"] != "tool_used":
                    continue
                checked += 1
                low, high = int(grader.get("min", 1)), grader.get("max")
                with self.subTest(case=case.parent.name, grader=grader["name"]):
                    self.assertTrue(high is None or low <= int(high), f"min {low} is above max {high}")
        self.assertGreater(checked, 0)


if __name__ == "__main__":
    unittest.main()
