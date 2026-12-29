"""Basic protection of the CI: every action is pinned to a full commit.

A tag can be moved to other code afterwards, a commit cannot. The version stands behind it
as a comment, so that Dependabot raises both together."""

from __future__ import annotations

import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
USES = re.compile(r"^\s*(?:-\s+)?[\"']?uses[\"']?\s*:\s*(.*)$")
PINNED = re.compile(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}\s+#\s+v\d+\.\d+\.\d+")


def unpinned(text: str) -> list[str]:
    """Values of ``uses`` without a full commit and version; actions of the repository itself (``./``) are free."""
    values = [hit.group(1).strip() for hit in map(USES.match, text.splitlines()) if hit]
    return [v for v in values if not v.startswith("./") and not PINNED.fullmatch(v)]


def test_all_actions_are_pinned_to_a_commit_with_version():
    files = sorted(p for p in WORKFLOWS.iterdir() if p.suffix in (".yml", ".yaml"))
    assert files
    assert {p.name: unpinned(p.read_text(encoding="utf-8")) for p in files} == {p.name: [] for p in files}


def test_error_case_tag_branch_short_commit_and_missing_version_are_found():
    commit = "a" * 40
    bad = ["o/r@v7", "o/r@main", f"o/r@{commit[:12]} # v7.0.1", f"o/r@{commit}", f"o/r@{commit} # v7"]
    assert unpinned("\n".join(f"      - uses: {b}" for b in bad)) == bad
    assert unpinned(f"      - uses: o/r@{commit} # v7.0.1\n        uses: ./local") == []
