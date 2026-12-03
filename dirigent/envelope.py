"""Approval envelope for unattended runs (DI-17).

A run without you starts only with an envelope in the Dirigent's folder
(``envelopes/<project>.json``). Its hash is written to the journal at the start; if it changes
during the run or goes missing, the run stops. An assignment outside
the envelope waits for you with a question.

Example::

    {"stages": ["review", "acceptance"], "paths": [], "net_targets": ["api.anthropic.com"],
     "repositories": ["demo"], "environment": ["ANTHROPIC_API_KEY"],
     "budget_total": 10, "budget_day": 3, "max_duration_minutes": 120, "parallel": 1,
     "check_commands": [["python", "-m", "pytest"]],
     "isolation": {"kind": "docker", "image": "dirigent-executor:1"}}

``isolation`` is required (DI-37): executor and check command then run in
a container (see ``isolation.py``). ``{"kind": "none", "reasoning": …}``
allows a run without a container, but only with a reason.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import isolation
from .common import hash_file, home, json_read, fits

VERBS = re.compile(r"\b(push|install|publish|deploy|release|upload|npm\s+i\b|pip\s+install)\b", re.IGNORECASE)
REQUIRED = ("stages", "paths", "net_targets", "repositories", "environment", "budget_total", "budget_day",
           "max_duration_minutes", "parallel", "check_commands", "isolation")


def path(project_name: str) -> Path:
    return home() / "envelopes" / f"{project_name}.json"


def load(project_name: str) -> tuple[dict[str, Any] | None, str | None, list[str]]:
    file = path(project_name)
    if not file.exists():
        return None, None, ["no approval envelope present"]
    data = json_read(file, {}) or {}
    absent = [f for f in REQUIRED if f not in data]
    if absent:
        return None, None, [f"envelope incomplete: {', '.join(absent)}"]
    error = isolation.spec_verify(data["isolation"])
    if error:
        return None, None, error
    return data, hash_file(file), []


def current_hash(project_name: str) -> str | None:
    return hash_file(path(project_name))


def protected_touched(text: str, write_area: list[str]) -> bool:
    home_text = str(home())
    # The old German folder names count too (DI-79): a migrated home may still have them.
    if home_text in text or any(f in text for f in ("envelopes/", "stop/", "huellen/", "stopp/")):
        return True
    return any(m.startswith(("..", "/")) or "guard" in m or "waechter" in m for m in write_area)


def assignment_verify(
    envelope: dict[str, Any],
    project_name: str,
    stage: str,
    stage_kind: str,
    write_area: list[str],
    assignment_text: str,
    environment: list[str],
    check_command: list[str] | None,
) -> tuple[list[str], list[str]]:
    """Returns (refusals, questions). Refusals halt hard, questions
    wait for you."""
    rejection: list[str] = []
    questions: list[str] = []
    if protected_touched(assignment_text, write_area):
        rejection.append("assignment touches the envelope, stop file or guard files")
    if project_name not in envelope["repositories"]:
        questions.append(f"repository {project_name} not in the envelope")
    if stage not in envelope["stages"] and stage_kind not in envelope["stages"]:
        questions.append(f"stage {stage} not in the envelope")
    for pattern in write_area:
        if not any(fits(pattern.replace("**", "x/x").replace("*", "x"), allowed) or pattern == allowed for allowed in envelope["paths"]):
            questions.append(f"write area {pattern} not in the envelope")
    for name in environment:
        if name not in envelope["environment"]:
            questions.append(f"environment variable {name} not in the envelope")
    if check_command is not None and list(check_command) not in [list(p) for p in envelope["check_commands"]]:
        questions.append("check command not in the envelope")
    hits = VERBS.findall(assignment_text)
    if hits:
        questions.append("assignment names " + ", ".join(sorted({t if isinstance(t, str) else t[0] for t in hits})))
    return rejection, questions
