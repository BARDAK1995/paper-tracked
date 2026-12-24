"""Inspect and upgrade the copy of tracked.sty beside a paper's main file.

The host asks the author and runs the paper's own build. Until that build
is accepted, keep the original in the paper's ignored work folder. A new
process can resume or cancel the upgrade without replaying any paper edits.
"""
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path

from . import PACKAGE_ROOT, UsageError, json_text, local_path, record, regular_file

SHIPPED = PACKAGE_ROOT / "tex" / "tracked.sty"
# SHA-256 of each distinct LF release from 0.1.0 through 0.1.4.
LEGACY = {
    "775ad16a1f174cc9d9bec64343e5480cec9069733272d9d9fa6780fd59dc80e7",
    "30097213282347003223289415db54e6942b21935164f3196906adc0373223a1",
    "8c4850b4aa772f5c58da0dec14797fb9c0075ad6a01dda6e4c6c7f85664c2467",
}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def release_digest(data: bytes) -> str:
    """Recognize Git line endings. Approval and recovery still use the original bytes."""
    return digest(data.replace(b"\r\n", b"\n"))


def main_file(paper: Path, name: str) -> Path:
    if not isinstance(name, str) or not name.strip():
        raise UsageError("The paper settings need a main .tex file.")
    relative = Path(name)
    path = local_path(paper, relative)
    if relative.parts[0].lower() == ".papertracked" or path.suffix != ".tex" or not path.is_file():
        raise UsageError(f"The main file {name} is not a .tex file in {paper}.")
    return path


def read_copy(paper: Path, path: Path) -> bytes | None:
    local_path(paper, path.relative_to(paper))
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not regular_file(info):
        raise UsageError(f"{path} must be a regular file with no other links.")
    return path.read_bytes()


class Macros:
    def __init__(self, paper: Path):
        self.paper = paper
        self.settings = record.paper_settings(paper)
        self.main = main_file(paper, self.settings.get("main"))
        self.path = self.main.with_name("tracked.sty")
        self.backup = local_path(paper, Path(".papertracked/work/tracked-upgrade.json"))
        self.current = SHIPPED.read_bytes()

    def status(self) -> dict:
        content = read_copy(self.paper, self.path)
        sha = digest(content) if content is not None else None
        if self.backup.exists():
            state = "pending"
        elif content is None:
            state = "missing"
        elif release_digest(content) == release_digest(self.current):
            state = "current"
        elif release_digest(content) in LEGACY:
            state = "legacy"
        else:
            state = "unknown"
        return {"file": self.path.relative_to(self.paper).as_posix(), "macros": state,
                "sha256": sha, "target_sha256": digest(self.current)}

    def require_current(self) -> None:
        state = self.status()["macros"]
        if state == "pending":
            raise UsageError("An upgrade of tracked.sty is pending. Finish or cancel it before continuing.")
        if state == "legacy":
            raise UsageError("An older tracked.sty can break a build. Ask the author before using upgrade-macros.")
        if state != "current":
            raise UsageError(f"{self.path} is {state}. Review the paper's macros before continuing.")

    def _replace(self, expected: bytes, replacement: bytes) -> None:
        """Stage beside the target so the final rename is atomic on its filesystem."""
        out = tempfile.NamedTemporaryFile(dir=self.path.parent, prefix=".tracked-", delete=False)
        temp = Path(out.name)
        try:
            with out:
                out.write(replacement)
                out.flush()
                os.fsync(out.fileno())
            temp.chmod(stat.S_IMODE(self.path.lstat().st_mode))
            if read_copy(self.paper, self.path) != expected:
                raise UsageError(f"{self.path} changed. No replacement made. Recovery file: {self.backup}")
            os.replace(temp, self.path)
        finally:
            temp.unlink(missing_ok=True)

    def outputs(self) -> dict:
        """Identify files that predate the upgrade, even on clocks ahead of ours."""
        stamps = {}
        for suffix in (".log", ".pdf"):
            path = local_path(self.paper, self.main.with_suffix(suffix).relative_to(self.paper))
            if path.is_file():
                info = path.stat()
                stamps[suffix] = [info.st_ino, info.st_mtime_ns, info.st_size]
        return stamps

    def begin(self, approved_sha256: str) -> dict:
        status = self.status()
        if status["macros"] == "current":
            return status
        if status["macros"] != "legacy" or status["sha256"] != approved_sha256:
            raise UsageError("Upgrade requires the exact SHA-256 of a known older tracked.sty approved by the author.")
        original = read_copy(self.paper, self.path)
        if original is None or digest(original) != approved_sha256:
            raise UsageError("The approved tracked.sty changed before the upgrade.")
        from . import storage
        before = self.outputs()
        storage.ensure(self.paper)
        self.backup.parent.mkdir(parents=True, exist_ok=True)
        with self.backup.open("x", encoding="utf-8", newline="\n") as out:
            json.dump({"main": self.settings["main"], "original": original.decode("utf-8"),
                       "sha256": approved_sha256, "target_sha256": status["target_sha256"],
                       "before": before}, out)
            out.flush()
            os.fsync(out.fileno())
        self._replace(original, self.current)
        return self.status()

    def recovery(self) -> tuple[bytes, dict]:
        data = read_copy(self.paper, self.backup)
        if data is None:
            raise UsageError("There is no pending upgrade of tracked.sty.")
        try:
            saved = json.loads(json_text(self.backup, data))
            original = saved["original"].encode("utf-8")
            if (saved["main"] != self.settings["main"] or saved["target_sha256"] != digest(self.current)
                    or saved["sha256"] != digest(original) or release_digest(original) not in LEGACY
                    or not isinstance(saved["before"], dict)):
                raise ValueError
        except (ValueError, TypeError, KeyError, AttributeError):
            raise UsageError(f"Cannot verify the upgrade in {self.backup}. Review it by hand.") from None
        return original, saved["before"]

    def cancel(self) -> dict:
        from . import storage
        original, _ = self.recovery()
        if read_copy(self.paper, self.path) not in (self.current, original):
            raise UsageError(f"{self.path} changed. No replacement made. Recovery file: {self.backup}")
        storage.ensure(self.paper)
        # An interruption may have left the backup but never replaced the original.
        if read_copy(self.paper, self.path) != original:
            self._replace(self.current, original)
        self.backup.unlink()
        return self.status()
