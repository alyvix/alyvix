# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Every relative link and picture of README.md and docs/*.md points to a file that exists,
and every heading that a link names is in its file."""

import re
from functools import cache
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
FENCE = re.compile(r"^(```|~~~).*?^\1", re.MULTILINE | re.DOTALL)
CODE_SPAN = re.compile(r"`[^`\n]*`")
LINK = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$", re.MULTILINE)
EXTERNAL = ("http://", "https://", "mailto:")


def documents() -> list[Path]:
    return [REPOSITORY / "README.md", *sorted((REPOSITORY / "docs").glob("*.md"))]


def prose(path: Path) -> str:
    """The text of a Markdown file without its code, where a link is only an example."""
    return CODE_SPAN.sub("", FENCE.sub("", path.read_text(encoding="utf-8")))


@cache
def anchors(path: Path) -> frozenset[str]:
    """The anchors of the headings of a Markdown file, made as GitHub makes them."""
    seen: dict[str, int] = {}
    found = set()
    for heading in HEADING.findall(FENCE.sub("", path.read_text(encoding="utf-8"))):
        slug = re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        found.add(slug if count == 0 else f"{slug}-{count}")
    return frozenset(found)


def broken(path: Path) -> list[str]:
    problems = []
    for target in LINK.findall(prose(path)):
        if target.startswith(EXTERNAL):
            continue
        file_part, _, anchor = target.partition("#")
        linked = (path.parent / file_part).resolve() if file_part else path
        if not linked.exists():
            problems.append(f"{target}: no such file")
        elif anchor and linked.suffix == ".md" and anchor not in anchors(linked):
            problems.append(f"{target}: no such heading")
    return problems


def test_anchors_follow_the_rules_of_github() -> None:
    assert {"the-wheel", "screenshots-and-artifacts-of-a-run"} <= anchors(
        REPOSITORY / "docs" / "architecture.md"
    ) | anchors(REPOSITORY / "docs" / "report-file.md")


def test_links_of_the_documents_point_to_what_exists() -> None:
    files = documents()
    assert len(files) > 1, "no document found: the search is broken"
    problems = [
        f"{path.relative_to(REPOSITORY).as_posix()}: {problem}"
        for path in files
        for problem in broken(path)
    ]
    assert not problems, "broken links:\n" + "\n".join(problems)
