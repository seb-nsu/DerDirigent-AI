"""Packages from GitHub issues (DI-72).

``dirigent issues <project>`` reads open issues with a label (default ``dirigent``) via
``gh`` and stores them as an intermediate snapshot in the home folder. The Dirigent then treats them like
backlog rows, with the id ``GH-<number>``. The intake gate checks them the same way; an
issue without a criterion with an error case does not start. The Dirigent does not write to the
repository or close issues: the pull request only names the reference.

Criteria in the issue text: a list under a heading "Acceptance criteria",
"Criteria" (or the German "Akzeptanzkriterien", "Kriterien"); otherwise lines starting with ``K1``, ``K2`` ….
Labels ``size:small``, ``risk:high``, ``track:refactor`` and ``target`` set the fields of the same name.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import legacy
from .executor.contract import process_execute, environment_build
from .backlog import Package, from_row
from .common import DirigentError, home, json_read, json_write, time_text

if TYPE_CHECKING:
    from .project import Project

DEFAULT_LABEL = "dirigent"
HEADING = re.compile(r"^#{1,6}\s*(akzeptanzkriterien|kriterien|acceptance criteria|criteria)\b", re.IGNORECASE)
POINT = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(?:K\d+\s*[:.)-]?\s*)?(.+?)\s*$")
K_LINE = re.compile(r"^\s*(?:[-*+]\s+)?K\d+\s*[:.)-]\s*(.+?)\s*$")


def gh_issues(repo: str, label: str) -> tuple[int, str, str]:
    """Calls ``gh issue list``; tests replace this function."""
    if not shutil.which("gh"):
        return -1, "", "gh not found"
    run = process_execute(["gh", "issue", "list", "--repo", repo, "--label", label, "--state", "open",
                               "--limit", "100", "--json", "number,title,body,url,labels"],
                              Path.cwd(), environment_build(["GH_TOKEN", "GITHUB_TOKEN"]), 120)
    return run.code, run.output, run.error


def criteria(text: str) -> list[str]:
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        if HEADING.match(line.strip()):
            found = []
            for following in lines[i + 1:]:
                if following.strip().startswith("#"):
                    break
                hits = POINT.match(following)
                if hits:
                    found.append(hits.group(1))
            if found:
                return found
    return [t.group(1) for t in (K_LINE.match(z) for z in lines) if t]


def to_line(issue: dict[str, Any]) -> dict[str, Any]:
    labels = [str(l.get("name", "")) if isinstance(l, dict) else str(l) for l in issue.get("labels") or []]
    line: dict[str, Any] = {
        "id": f"GH-{issue['number']}",
        "story": str(issue.get("title") or "").strip(),
        "criteria": criteria(str(issue.get("body") or "")),
        "issue": issue.get("url"),
    }
    for label in labels:
        keys, _, value = label.partition(":")
        keys, value = legacy.name(keys), legacy.name(value)
        if keys in ("size", "risk", "track", "planning") and value:
            line[keys] = value
        elif legacy.name(label) == "target":
            line["target"] = "yes"
    return line


def _path(project: "Project") -> Path:
    return home() / "issues" / f"{project.name}.json"


def fetch(project: "Project", repo: str | None = None, label: str | None = None) -> dict[str, Any]:
    spec = project.settings_main_branch().get("issues") or {}
    repo = repo or spec.get("repo") or (project.settings_main_branch().get("mirror") or {}).get("repo")
    label = label or spec.get("label") or DEFAULT_LABEL
    if not repo:
        raise DirigentError("No repository: pass --repo or set issues.repo in .claude/workflow.json")
    code, output, error = gh_issues(repo, label)
    if code != 0:
        raise DirigentError(f"gh issue list failed ({code}): {(error or output).strip()[-300:]}")
    try:
        data = json.loads(output or "[]")
    except json.JSONDecodeError as error_json:
        raise DirigentError("gh issue list returned no JSON") from error_json
    lines = [to_line(i) for i in data if isinstance(i, dict) and "number" in i]
    snapshot = {"repo": repo, "label": label, "time": time_text(), "lines": lines}
    json_write(_path(project), snapshot)
    return snapshot


def packages(project: "Project", existing: list[Package]) -> list[Package]:
    """Packages from the last snapshot of the issues, without those whose id is already in the backlog."""
    path = _path(project)
    if not path.exists():
        return []
    ids = {p.id for p in existing}
    return [from_row(z) for z in (json_read(path).get("lines") or []) if z.get("id") not in ids]
