"""Tracked revisions, PDF annotations and a per-paper record for LaTeX."""
import json
import os
import re
import stat
import tempfile
from pathlib import Path

__version__ = "0.2.1"
API_VERSION = 2
PACKAGE_ROOT = Path(__file__).resolve().parent

# A device basename stays reserved even with an extension, e.g. NUL.tex.
_DEVICE = re.compile(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]")


class UsageError(Exception):
    """A wrong argument, or a paper in a state the command cannot use. The message says what to fix."""


def json_text(path: Path | str, data: bytes) -> str:
    """Decode a JSON or JSON Lines file once, allowing a leading UTF-8 byte order mark."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise UsageError(f"{path} is not UTF-8. Save the file as UTF-8.") from None
    # An unescaped NUL is never JSON, even when UTF-16 without a BOM decodes as ASCII.
    if "\0" in text:
        raise UsageError(f"{path} contains a null byte. Save the JSON file as UTF-8.")
    return text


def load_json(path: Path, what: str):
    try:
        return json.loads(json_text(path, path.read_bytes()))
    except (OSError, json.JSONDecodeError) as err:
        raise UsageError(f"The {what} file {path} cannot be read as JSON ({err}).") from None


def redirected(info: os.stat_result) -> bool:
    """Windows junctions redirect paths. Ordinary cloud placeholders need not."""
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_reparse_tag", 0) & 0x20000000)


def regular_file(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not redirected(info)


def local_path(paper: Path, relative: Path) -> Path:
    """Keep paper inputs, recovery files and records inside their paper."""
    if relative.anchor or ".." in relative.parts or not relative.parts:
        raise UsageError(f"{relative} must be a path inside the paper folder.")
    path = paper
    for part in relative.parts:
        if os.name == "nt" and (part.endswith((" ", ".")) or re.search(r'[\x00-\x1f:*?"<>|]', part)
                                or _DEVICE.fullmatch(part.partition(".")[0].rstrip(" ").upper())):
            raise UsageError(f"{relative} is not a regular path inside this paper.")
        path = path / part
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if redirected(info):
            raise UsageError(f"{path} is a link. Use a regular file or folder inside the paper.")
        if not stat.S_ISDIR(info.st_mode) and not regular_file(info):
            raise UsageError(f"{path} must be a regular file with no other links.")
    return path


def write_file(path: Path, content: bytes, *, expected: bytes | None = None) -> None:
    """Replace only the bytes the caller read. None means the target must be new."""
    out = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".papertracked-", delete=False)
    temporary = Path(out.name)
    try:
        with out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        local_path(path.parent, Path(path.name))
        if expected is None:
            if path.exists():
                raise UsageError(f"{path} already exists. No file was replaced.")
        else:
            if path.read_bytes() != expected:
                raise UsageError(f"{path} changed while it was being read. Review the file before continuing.")
            temporary.chmod(stat.S_IMODE(path.stat().st_mode))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
