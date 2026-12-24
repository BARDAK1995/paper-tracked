"""Prepare an isolated, reviewable source tree and distribution archives.

This tool only reads Git. A draft uses the current files. To prepare a fixed
candidate, give a full --revision as well as the public --parent and --tree
from the release review. Output must be a new directory outside the checkout.
No publication, staging, account access or network connection is involved.
"""
import argparse
import hashlib
import json
import re
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from compose import ROOT, skills

MANIFEST = "tools/public-files.txt"
MODE = "100644"


def git(*args, data=None):
    return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=ROOT, input=data)


def object_id(kind, data):
    """Standard Git SHA-1 object ID for comparing to the separately fetched public tree."""
    header = f"{kind} {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data, usedforsecurity=False).hexdigest()


def tree_id(blobs):
    tree = {}
    for path, data in blobs.items():
        parent = tree
        *parts, name = path.split("/")
        for part in parts:
            parent = parent.setdefault(part, {})
        parent[name] = object_id("blob", data)

    def encode(items):
        entries = []
        for name, value in items.items():
            folder = isinstance(value, dict)
            oid = encode(value) if folder else value
            mode = "40000" if folder else MODE
            entries.append((name + "/" if folder else name, f"{mode} {name}\0".encode() + bytes.fromhex(oid)))
        return object_id("tree", b"".join(data for _, data in sorted(entries)))

    return encode(tree)


def full_id(value):
    if not re.fullmatch("[0-9a-f]{40}", value):
        raise ValueError("Specify full lowercase Git object IDs.")
    return value


def paths(names):
    """Reject aliases, links into Git state and non-portable names before writing anything."""
    seen = set()
    for name in names:
        path = PurePosixPath(name)
        if (not re.fullmatch(r"[A-Za-z0-9._/-]+", name) or path.is_absolute()
                or not path.parts or name != path.as_posix()
                or any(part.casefold() == ".git" or part.endswith(".") for part in path.parts)
                or name.casefold() in seen):
            raise ValueError(f"Invalid or duplicate path {name!r}.")
        seen.add(name.casefold())
        yield name


def read_regular(root, name):
    path = root
    for part in name.split("/"):
        path /= part
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) & 0x20000000:
            raise ValueError(f"Linked path {name}.")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o111:
        raise ValueError(f"Expected an ordinary, non-executable file at {name}.")
    return path.read_bytes()


def git_files(ref, selection=None):
    listing = git("ls-tree", "-r", "-z", full_id(ref))
    rows = {}
    for item in listing.split(b"\0"):
        if not item:
            continue
        header, name = item.split(b"\t", 1)
        name = name.decode("utf-8")
        if selection is not None and name not in selection:
            continue
        mode, kind, oid = header.decode().split()
        if (mode, kind) != (MODE, "blob"):
            raise ValueError(f"Unreviewed mode or object type for {name}.")
        rows[name] = oid
    if selection is not None and set(rows) != set(selection):
        raise ValueError(f"Missing paths in revision: {sorted(set(selection) - set(rows))}")
    payload = git("cat-file", "--batch", data="".join(oid + "\n" for oid in rows.values()).encode())
    result = {}
    pos = 0
    for name in paths(rows):
        end = payload.index(b"\n", pos)
        oid, kind, size = payload[pos:end].decode().split()
        pos = end + 1
        data = payload[pos:pos + int(size)]
        pos += int(size) + 1
        if oid != rows[name] or kind != "blob" or object_id("blob", data) != oid:
            raise ValueError(f"Cannot read {name} from the specified revision.")
        result[name] = data
    return result


def selected(revision):
    listing = git_files(revision, [MANIFEST])[MANIFEST] if revision else read_regular(ROOT, MANIFEST)
    names = list(paths(listing.decode("utf-8").splitlines()))
    if MANIFEST not in names or names != sorted(names):
        raise ValueError("The sorted public inventory must include itself.")
    files = git_files(revision, names) if revision else {name: read_regular(ROOT, name) for name in names}
    for script in (MANIFEST, "tools/release.py", "tools/compose.py"):
        if files[script] != read_regular(ROOT, script):
            raise ValueError(f"Run the selected revision of {script}.")
    return files


def materialize(root, files):
    root.mkdir()
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as out:
            out.write(data)
        path.chmod(0o644)


def check_materialized(root, files):
    """The returned folder must contain exactly the selected files and their directories."""
    expected = set(files)
    for name in files:
        expected.update(p.as_posix() for p in PurePosixPath(name).parents if p.parts)
    pending = [root]
    while pending:
        folder = pending.pop()
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_reparse_tag", 0) & 0x20000000:
            raise ValueError(f"Expected an ordinary directory at {folder}.")
        for path in folder.iterdir():
            name = path.relative_to(root).as_posix()
            if name not in expected:
                raise ValueError(f"Unreviewed path in the built tree: {name}.")
            expected.remove(name)
            if name in files:
                if read_regular(root, name) != files[name]:
                    raise ValueError(f"Build modified a reviewed file: {name}.")
            else:
                pending.append(path)
    if expected:
        raise ValueError(f"Missing paths in the built tree: {sorted(expected)}")


def changed_files(before, after):
    rows = []
    for name in sorted(before.keys() | after.keys()):
        row = {"path": name, "mode": MODE}
        if name in before:
            row["previous"] = object_id("blob", before[name])
        if name in after:
            data = after[name]
            row.update(blob=object_id("blob", data), bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        row["status"] = ("added" if name not in before else "deleted" if name not in after else
                         "unchanged" if before[name] == after[name] else "modified")
        rows.append(row)
    return rows


def make_patch(folder):
    # A move is a deletion plus an addition in the inventory. A rename header
    # from --no-index would include our temporary directory names as real paths.
    command = ["git", "--no-optional-locks", "-c", "core.autocrlf=false", "diff", "--no-index", "--binary",
               "--no-renames", "--no-prefix", "--no-ext-diff", "--no-textconv", "--no-color",
               "--", "base", "public"]
    result = subprocess.run(command, cwd=folder, stdout=subprocess.PIPE)
    if result.returncode not in (0, 1):
        raise ValueError("Could not generate a complete diff against the public tree.")
    return result.stdout


def build(source, work, dist, files):
    """Build offline from the selected tree, without copying build caches into the result."""
    for name, data in skills(source):
        if files.get(name) != data:
            raise ValueError(f"The rendered skill differs from the approved source at {name}.")
    for host in ("claude", "codex"):
        prefix = f"plugins/{host}/"
        catalog = ".agents/plugins/marketplace.json" if host == "codex" else ".claude-plugin/marketplace.json"
        plugin = "plugin.json" if host == "codex" else ".claude-plugin/plugin.json"
        entry, = json.loads(files[catalog])["plugins"]
        expected = "./" + prefix.rstrip("/")
        path = entry["source"] if host == "claude" else entry["source"]["path"]
        if path != expected or json.loads(files[prefix + plugin])["name"] != entry["name"]:
            raise ValueError(f"{catalog} does not identify the selected plugin.")
        if files.get(prefix + "LICENSE") != files["LICENSE"]:
            raise ValueError(f"The {host} plugin is missing the project license.")
    dist.mkdir()
    subprocess.run(["uv", "build", "--offline", "--no-config", "--no-cache", "--no-index", "--no-sources",
                    "--no-python-downloads", "--python", sys.executable, "--out-dir", work, source],
                   cwd=source, check=True)
    for pattern in ("papertracked-*.whl", "papertracked-*.tar.gz"):
        archive, = work.glob(pattern)
        (dist / archive.name).write_bytes(read_regular(work, archive.name))
    prefix = "plugins/codex/"
    with zipfile.ZipFile(dist / "papertracked-codex.zip", "x") as archive:
        for name, data in sorted(files.items()):
            if name.startswith(prefix):
                item = zipfile.ZipInfo(name[len(prefix):])
                item.create_system = 3
                item.external_attr = 0o100644 << 16
                archive.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def prepare(output: Path, parent: str, tree: str, revision: str | None):
    output = output.absolute()
    if (output.resolve().is_relative_to(ROOT) or output.exists() or output.is_symlink()
            or not output.parent.is_dir()):
        raise ValueError("Choose an unused path in an existing directory outside the checkout.")
    head = git("rev-parse", "HEAD").decode().strip()
    if revision and git("rev-parse", "--verify", revision + "^{commit}").decode().strip() != revision:
        raise ValueError("Specify the exact approved commit.")
    parent_tree = subprocess.run(["git", "--no-optional-locks", "rev-parse", "--quiet", "--verify",
                                  parent + "^{tree}"], cwd=ROOT, stdout=subprocess.PIPE)
    if parent_tree.returncode == 0 and parent_tree.stdout.decode().strip() != tree:
        raise ValueError("The parent commit and reviewed tree disagree.")
    before = git_files(tree)
    if tree_id(before) != tree:
        raise ValueError("The reviewed tree must identify a complete public snapshot.")
    after = selected(revision)
    with tempfile.TemporaryDirectory(prefix="papertracked-release-", dir=output.parent) as tmp:
        temp = Path(tmp)
        ready = temp / "review"
        ready.mkdir()
        materialize(ready / "base", before)
        materialize(ready / "public", after)
        patch = make_patch(ready)
        # Keep neither the old tree nor the private checkout inside the candidate.
        (ready / "base").rename(temp / "base")
        build(ready / "public", temp / "build", ready / "dist", after)
        if after != selected(revision) or git("rev-parse", "HEAD").decode().strip() != head:
            raise ValueError("An input changed during packaging. Prepare a new review.")
        check_materialized(ready / "public", after)
        (ready / "changes.patch").write_bytes(patch)
        inventory = {
            "source": {"kind": "revision" if revision else "working", "revision": revision, "head": head},
            "parent": parent, "parent_tree": tree, "parent_binding": "external" if parent_tree.returncode else "local",
            "tree": tree_id(after), "files": changed_files(before, after),
            "patch_sha256": hashlib.sha256(patch).hexdigest(),
            "artifacts": {p.name: {"sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "bytes": p.stat().st_size}
                          for p in sorted((ready / "dist").iterdir())},
        }
        (ready / "inventory.json").write_text(json.dumps(inventory, indent=2) + "\n", encoding="utf-8", newline="\n")
        if output.exists() or output.is_symlink():
            raise ValueError("The destination appeared during packaging.")
        ready.rename(output)
    print(f"Local {inventory['source']['kind']} candidate {inventory['tree']} in {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--parent", required=True, type=full_id, help="Reviewed public commit ID.")
    parser.add_argument("--tree", required=True, type=full_id, help="Reviewed public tree ID, also available locally.")
    parser.add_argument("--revision", type=full_id, help="Approved private revision. Omission makes a draft.")
    args = parser.parse_args()
    try:
        prepare(args.output, args.parent, args.tree, args.revision)
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(2, f"release: {error}\n")
