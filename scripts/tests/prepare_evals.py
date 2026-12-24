"""Assemble an isolated Claude plugin with its eval cases. Does not run any evals.

Run from the source tree with Python 3.10+. The only output on success is the
path of a newly created temporary folder. Keep that folder until you have
reviewed the results. A marketplace install never contains these test files.
"""
import shutil
import stat
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLAUDE = "plugins/claude"
CASES = ("setup", "setup-build-failure", "setup-upgrade", "round", "round-questions", "finalize", "finalize-all")
EVALS = {
    "scripts/tests/fixtures/tracked-v0.1.3.sty",
    "evals/scaffold.sh", "evals/round/notes.json", "evals/round-questions/notes1.json",
    "evals/round-questions/notes2.json", "evals/round-questions/replies1.json",
    *(f"evals/{case}/{name}" for case in CASES for name in ("case.yaml", "scaffold.sh")),
}
EXAMPLE = {
    "example/main.tex", "example/refs.bib", "example/fixtures/finalize1.json",
    "example/fixtures/notes1.json", "example/fixtures/round1.json",
}


def read(root, name):
    target = root
    for part in name.split("/"):
        target /= part
        info = target.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) & 0x20000000:
            raise ValueError(f"Linked path in eval input {name}")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"Expected an ordinary file at {name}")
    return target.read_bytes()


def prepare(root=ROOT):
    plugin = root / CLAUDE
    names = {p.relative_to(plugin).as_posix() for p in plugin.rglob("*") if not p.is_dir()}
    expected = {"README.md", "LICENSE", ".claude-plugin/plugin.json", ".claude-plugin/icon.png", "agents/writer.md",
                *(f"skills/{name}/SKILL.md" for name in ("setup", "round", "finalize"))}
    if names != expected:
        raise ValueError(f"Review the Claude plugin inventory before evaluating: {sorted(names ^ expected)}")
    cases = {p.parent.name for p in (root / "evals").glob("*/case.yaml")}
    if cases != set(CASES):
        raise ValueError(f"Unexpected case inventory: {sorted(cases ^ set(CASES))}")
    files = {name: read(root, f"{CLAUDE}/{name}") for name in names}
    files.update({name: read(root, name) for name in EVALS | EXAMPLE})
    target = Path(tempfile.mkdtemp(prefix="papertracked-evals-"))
    try:
        for name, data in files.items():
            path = target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as f:
                f.write(data)
        return target
    except BaseException:
        shutil.rmtree(target)
        raise


if __name__ == "__main__":
    print(prepare())
