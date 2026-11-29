"""Every relative link in the Markdown docs resolves.

The README, CONTRIBUTING.md and every file in ``docs/`` link to each other. A link
whose file is missing, or whose ``#anchor`` names no heading in that file, is a broken
link, and it is easy to create one when a section moves.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = [ROOT / "README.md", ROOT / "CONTRIBUTING.md", *sorted((ROOT / "docs").glob("*.md"))]

FENCE = re.compile(r"^```.*?^```[^\n]*$", re.S | re.M)
INLINE_CODE = re.compile(r"`[^`\n]*`")
LINK = re.compile(r"\]\(\s*([^)\s]+)\s*\)")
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
        if re.match(r"^(https?:|mailto:)", target):
            continue
        file_part, _, anchor = target.partition("#")
        destination = (path.parent / file_part).resolve() if file_part else path
        if not destination.exists():
            problems.append(f"{target}: {destination.relative_to(ROOT)} does not exist")
        elif anchor and destination.suffix == ".md" and anchor not in _anchors(destination):
            problems.append(f"{target}: no heading in {destination.relative_to(ROOT)}")
    return problems


@pytest.mark.parametrize("doc", DOCS, ids=lambda doc: str(doc.relative_to(ROOT)))
def test_every_relative_link_resolves(doc: Path) -> None:
    assert _broken_links(doc) == []


def test_every_docs_page_is_linked_from_the_readme() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    unlinked = [
        doc.name for doc in sorted((ROOT / "docs").glob("*.md")) if f"docs/{doc.name}" not in readme
    ]
    assert unlinked == []


@pytest.mark.parametrize("doc", sorted((ROOT / "docs").glob("*.md")), ids=lambda doc: doc.name)
def test_a_docs_page_has_exactly_one_top_level_heading(doc: Path) -> None:
    assert len(re.findall(r"^# .+$", _prose(doc), re.M)) == 1
