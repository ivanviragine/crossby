"""Every relative link in the Markdown docs resolves.

The README, CONTRIBUTING.md and every file in ``docs/`` link to each other. A link
whose file is missing, or whose ``#anchor`` names no heading in that file, is a broken
link, and it is easy to create one when a section moves.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = [ROOT / "README.md", ROOT / "CONTRIBUTING.md", *sorted((ROOT / "docs").glob("*.md"))]

FENCE = re.compile(r"^```.*?^```[^\n]*$", re.S | re.M)
INLINE_CODE = re.compile(r"`[^`\n]*`")
LINK = re.compile(r"\]\(\s*([^)\s]+)\s*\)")
# The README is also the PyPI project page, which does not resolve relative links, so it
# links to other files by this URL; the test maps it back onto the checkout.
REPO_URL = "https://github.com/ivanviragine/crossby/blob/main/"
HEADING = re.compile(r"^#{1,6} +(.*?) *#*$", re.M)


def _prose(path: Path) -> str:
    """The file's text without fenced code blocks, where ``#`` lines are not headings."""
    return FENCE.sub("", path.read_text(encoding="utf-8"))


def _slug(title: str) -> str:
    """GitHub's heading anchor: lowercase, punctuation dropped, spaces to hyphens."""
    return re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")


def _anchors(path: Path) -> set[str]:
    """Every anchor a heading in ``path`` provides, duplicates numbered as GitHub does."""
    seen: dict[str, int] = {}
    anchors: set[str] = set()
    for title in HEADING.findall(_prose(path)):
        slug = _slug(title)
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        anchors.add(slug if count == 0 else f"{slug}-{count}")
    return anchors


def _broken_links(path: Path) -> list[str]:
    problems: list[str] = []
    for target in LINK.findall(INLINE_CODE.sub("", _prose(path))):
        in_repo = target.startswith(REPO_URL)
        if re.match(r"^(https?:|mailto:)", target) and not in_repo:
            continue
        file_part, _, anchor = target.removeprefix(REPO_URL).partition("#")
        if in_repo:
            destination = (ROOT / file_part).resolve()
        else:
            destination = (path.parent / file_part).resolve() if file_part else path
        if not destination.exists():
            problems.append(f"{target}: {destination.relative_to(ROOT)} does not exist")
        elif anchor and destination.suffix == ".md" and anchor not in _anchors(destination):
            problems.append(f"{target}: no heading in {destination.relative_to(ROOT)}")
    return problems


@pytest.mark.parametrize("doc", DOCS, ids=lambda doc: str(doc.relative_to(ROOT)))
def test_every_relative_link_resolves(doc: Path) -> None:
    assert _broken_links(doc) == []


def test_every_published_docs_page_is_linked_from_the_readme() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    # Local drafts still get link and heading checks, but don't belong in the public index.
    if (ROOT / ".git").exists():
        pages = subprocess.check_output(
            ["git", "ls-files", "-z", "--", ":(glob)docs/*.md"], cwd=ROOT, text=True
        ).split("\0")
    else:
        pages = [f"docs/{doc.name}" for doc in (ROOT / "docs").glob("*.md")]
    assert [page for page in pages if page and page not in readme] == []


@pytest.mark.parametrize("doc", sorted((ROOT / "docs").glob("*.md")), ids=lambda doc: doc.name)
def test_a_docs_page_has_exactly_one_top_level_heading(doc: Path) -> None:
    assert len(re.findall(r"^# .+$", _prose(doc), re.M)) == 1


def test_the_readme_links_to_other_files_by_absolute_url() -> None:
    """PyPI shows the README as the project page and does not resolve relative links."""
    targets = LINK.findall(INLINE_CODE.sub("", _prose(ROOT / "README.md")))
    relative = [t for t in targets if not re.match(r"^(https?:|mailto:|#)", t)]
    assert relative == []
