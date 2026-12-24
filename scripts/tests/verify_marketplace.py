"""Exercise one installed official CLI on a local, reviewed two-catalog tree.

Run from the review checkout with 'codex' or 'claude' and the path to the
projected public tree. Uses no credentials or active settings. No model runs.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from isolated import environment, execute  # noqa: E402
from test_release import CATALOGS, PLUGINS, PUBLIC, SKILLS, check_plugin_assets, file_map  # noqa: E402


def installed_cli(host):
    name = "codex.cmd" if host == "codex" and os.name == "nt" else host
    found = shutil.which(name)
    if not found:
        found = Path.home() / ".local/bin" / name
    return Path(found).resolve(strict=True)


def check(host, source):
    if not __debug__:
        raise ValueError("Run marketplace verification without Python optimization.")
    cli = installed_cli(host)
    original = file_map(source)
    assert set(original) == PUBLIC, sorted(set(original) ^ PUBLIC)
    with tempfile.TemporaryDirectory(prefix="pt-market-") as tmp:
        work = Path(tmp)
        env = environment(work / "profile")
        root = work / "catalog"
        shutil.copytree(source, root, symlinks=True)
        assert file_map(root) == original
        plugin = root / "plugins" / host
        expected = file_map(plugin)
        assert set(expected) == PLUGINS[host]
        check_plugin_assets(host, expected)
        target = ".claude-plugin/plugin.json" if host == "claude" else "plugin.json"
        manifest = json.loads(expected[target])
        catalog = json.loads((root / CATALOGS[host]).read_bytes())
        ident = manifest["name"] + "@" + catalog["name"]
        assert ident == "paper-tracked@paper-tracked"

        def invoke(*args):
            result = execute([cli, "plugin", *args, "--json"], work, env, timeout=90)
            return json.loads(result.stdout)

        print(execute([cli, "--version"], work, env).stdout.strip(), flush=True)
        if host == "claude":
            for folder in (root, plugin):
                info = invoke("validate", folder)
                assert info["success"] and not info["manifest"]["errors"]
                print("Validation", info["manifest"]["type"], "warnings", info["manifest"]["warnings"])
            assert set(info["provides"]["skills"]) == {"paper-tracked:" + skill for skill in SKILLS}
            assert not info["provides"]["mcpServers"]
            added = invoke("marketplace", "add", root)
            assert (added["outcome"], added["marketplace"]) == ("ok", catalog["name"])
            installed = invoke("install", ident)
            assert (installed["outcome"], installed["pluginId"]) == ("ok", ident)
            item, = [row for row in invoke("list") if row["id"] == ident]
            assert item["scope"] == "user" and item["enabled"]
            cached = Path(item["installPath"]).resolve(strict=True)
            assert cached.is_relative_to(Path(env["CLAUDE_CONFIG_DIR"]).resolve())
        else:
            added = invoke("marketplace", "add", root)
            assert added["marketplaceName"] == catalog["name"] and not added["alreadyAdded"]
            assert Path(added["installedRoot"]).samefile(root)
            installed = invoke("add", ident)
            assert (installed["pluginId"], installed["version"]) == (ident, manifest["version"])
            item, = [row for row in invoke("list")["installed"] if row["pluginId"] == ident]
            assert item["installed"] and item["enabled"] and Path(item["source"]["path"]).samefile(plugin)
            cached = Path(installed["installedPath"]).resolve(strict=True)
            assert cached.is_relative_to(Path(env["CODEX_HOME"]).resolve())
        assert item["version"] == manifest["version"]
        assert file_map(cached) == expected, "Installed files differ from the reviewed host folder"
        assert file_map(source) == original
        print(host, ident, item["version"], "enabled with", len(expected), "exact files in a temporary home")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", choices=sorted(PLUGINS))
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    check(args.host, args.source.resolve(strict=True))
