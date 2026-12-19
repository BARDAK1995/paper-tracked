"""Library of the PaperTracked scripts."""
import json
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]


class UsageError(Exception):
    """A wrong argument, or a paper in a state the command cannot use. The message says what to fix."""


def plugin_version() -> str:
    manifest = PLUGIN_ROOT / ".claude-plugin" / "plugin.json"
    return json.loads(manifest.read_text(encoding="utf-8"))["version"]
