"""Local display and metadata checks for a wheel and sdist. No publishing or credentials.

Run with Python 3.11+ in a separate validation environment containing Twine,
packaging, trove-classifiers, and readme-renderer[md]. Supply the distribution
folder and its source root. The application itself requires none of these tools.
"""
import argparse
import hashlib
import re
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from html.parser import HTMLParser
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit

from packaging.metadata import Metadata
from readme_renderer.markdown import render
from trove_classifiers import classifiers, deprecated_classifiers


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.links = []
        self.images = []
        self.identifiers = []
        self.body = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        if "id" in dict(attrs):
            self.identifiers.append(dict(attrs)["id"])
        if tag == "a":
            self.links.append(dict(attrs).get("href"))
        if tag == "img":
            self.images.append(dict(attrs).get("src"))

    def handle_data(self, data):
        self.body.append(data)


def verify(dist, source):
    if not __debug__:
        raise ValueError("Run metadata verification without Python optimization.")
    project = tomllib.loads((source / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    readme = (source / "docs/PYPI.md").read_bytes()
    wheel, = dist.glob("*.whl")
    sdist, = dist.glob("*.tar.gz")
    for name in ("twine", "packaging", "trove-classifiers", "readme-renderer"):
        print(name, version(name), flush=True)
    subprocess.run([sys.executable, "-I", "-B", "-m", "twine", "check", "--strict", wheel, sdist],
                   check=True, timeout=60, stdin=subprocess.DEVNULL)
    stem = "papertracked-" + project["version"]
    with zipfile.ZipFile(wheel) as whl, tarfile.open(sdist, "r:gz") as src:
        raw = whl.read(stem + ".dist-info/METADATA")
        assert src.extractfile(stem + "/PKG-INFO").read() == raw
        assert src.extractfile(stem + "/docs/PYPI.md").read() == readme
    meta = Metadata.from_email(raw, validate=True)
    assert meta.name == project["name"] == "papertracked"
    assert str(meta.version) == project["version"]
    assert meta.summary == project["description"]
    assert meta.project_urls == project["urls"]
    assert meta.keywords == project["keywords"]
    assert meta.license_expression == project["license"]
    assert meta.classifiers == project["classifiers"]
    assert len(meta.classifiers) == len(set(meta.classifiers))
    for value in meta.classifiers:
        assert value in classifiers and value not in deprecated_classifiers, value
    assert meta.description_content_type == "text/markdown"
    assert raw.split(b"\n\n", 1)[1] == readme
    # Twine does not render Markdown. Use the default PyPI renderer explicitly.
    markdown = readme.decode("utf-8")
    html = render(markdown)
    assert html
    page = Page()
    page.feed(html)
    page.close()
    assert page.tags.count("h1") == 1
    assert page.tags.count("h2") == len(re.findall(r"^## ", markdown, re.M)) > 0
    assert page.tags.count("pre") == markdown.count("```") // 2 > 0
    assert not {"iframe", "script", "form"}.intersection(page.tags)
    links = re.findall(r"(?<!!)\[[^\]]+\]\(([^)]+)\)", markdown)
    images = re.findall(r"!\[[^\]]+\]\(([^)]+)\)", markdown)
    internal = [link for link in page.links if link.startswith("#")]
    external = [link for link in page.links if not link.startswith("#")]
    for link in internal:
        assert page.identifiers.count(link[1:]) == 1, (link, page.identifiers)
    assert links and external == links, external
    assert page.images == images, page.images
    for link in external + images:
        parsed = urlsplit(link)
        assert parsed.scheme == "https" and parsed.hostname and not parsed.username, link
    visible = "".join(page.body)
    for code in re.findall(r"^```\w+\n(.*?)^```", markdown, re.M | re.S):
        assert code.strip() in visible, code
    print("Valid metadata and exact Markdown", len(readme), hashlib.sha256(readme).hexdigest())
    print("Rendered", len(html.encode("utf-8")), "bytes,", page.tags.count("pre"), "code blocks,",
          len(external), "absolute links,", len(images), "images,", len(internal), "anchors,", len(meta.classifiers), "current classifiers")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    verify(args.dist.resolve(), args.source.resolve())
