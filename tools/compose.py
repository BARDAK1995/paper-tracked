"""Compose both hosts' three installed skills from the same revision rules.

Publishable files are kept in the marketplace folders. Edit authoring/*.md and
the writer in the Claude plugin, then run this tool after wording review.
"""
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOSTS = ("claude", "codex")
SKILLS = ("setup", "round", "finalize")


def render(source: str, host: str, writer: str) -> str:
    if host not in HOSTS:
        raise ValueError(f"Unknown host {host}")
    section = None
    result = []
    for line in source.splitlines():
        if line in ("<!-- claude -->", "<!-- codex -->"):
            if section is not None:
                raise ValueError("Nested host section.")
            section = line.split()[1]
        elif line == "<!-- end -->":
            if section is None:
                raise ValueError("Unmatched end of host section.")
            section = None
        elif section is None or host == section:
            if line == "<!-- writer -->":
                _, body = writer.split("\n---\n", 1)
                result.extend("> " + text if text else ">" for text in body.strip().splitlines())
            elif line.startswith("<!-- "):
                raise ValueError(f"Unknown directive {line}")
            else:
                result.append(line.replace("{{host}}", host))
    if section:
        raise ValueError("Unclosed host section.")
    return "\n".join(result).rstrip() + "\n"


def skills(root: Path):
    writer = (root / "plugins/claude/agents/writer.md").read_text(encoding="utf-8")
    for name in SKILLS:
        template = (root / "authoring" / (name + ".md")).read_text(encoding="utf-8")
        for host in HOSTS:
            path = f"plugins/{host}/skills/{name}/SKILL.md"
            yield path, render(template, host, writer).encode("utf-8")


def compose(root: Path) -> None:
    rendered = dict(skills(root))
    for name, data in rendered.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    compose(ROOT)
