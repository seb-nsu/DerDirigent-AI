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

``budget_total`` covers all unattended runs under this envelope (same hash), ``budget_day``
all steps of the project on one day, ``max_duration_minutes`` one unattended run or one
night. All three are checked before every step; a step that already works may finish.
Every change of the file is a new approval, so the total then counts from zero.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import isolation
from .budget import Budget
from .common import hash_file, home, json_read, fits, now, time_text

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
    error = isolation.spec_verify(data["isolation"]) + limits_verify(data)
    if error:
        return None, None, error
    return data, hash_file(file), []


def limits_verify(data: dict[str, Any]) -> list[str]:
    """Limits must be numbers. A typing error must never turn a limit off."""
    errors = []
    for name in ("budget_total", "budget_day", "max_duration_minutes"):
        value = data[name]
        if value is None and name == "budget_day":
            continue  # no daily limit, the total still applies
        number = isinstance(value, (int, float)) and not isinstance(value, bool)
        if not number or not 0 <= value < float("inf"):
            errors.append(f"envelope: {name} must be a number from 0 up, not {value!r}")
    return errors


def budget_rest(envelope: dict[str, Any], envelope_hash: str | None, budget: Budget) -> tuple[float, str]:
    """What the envelope still allows, and the text of the tighter limit.

    Unknown cost or a different unit makes the limit uncheckable and counts as used up,
    as with the budget per run (DI-07)."""
    runs = {e["run"] for e in budget.events
            if e["kind"] == "run_started" and e.get("unattended") and e.get("envelope_hash") == envelope_hash}
    midnight = time_text(now().replace(hour=0, minute=0, second=0, microsecond=0))
    limits = [("total budget", envelope["budget_total"], budget.snapshot(runs=runs))]
    if envelope["budget_day"] is not None:
        limits.append(("daily budget", envelope["budget_day"], budget.snapshot(since=midnight)))
    reserved = sum(float(r["amount"]) for r in budget.reservations().values())
    rests = []
    for name, limit, spent in limits:
        if not spent.checkable:
            why = f"{spent.unknown} step(s) without known cost" if spent.unknown else "cost in a different unit"
            return 0.0, f"{name} of the envelope not checkable: {why}"
        rests.append((float(limit) - spent.total - reserved, f"{name} of the envelope ({limit})"))
    return min(rests)


def budget_verify(envelope: dict[str, Any], envelope_hash: str | None, budget: Budget,
                  projection: float | None = None) -> str:
    """Empty when the next step may start, otherwise the reason."""
    rest, text = budget_rest(envelope, envelope_hash, budget)
    if "not checkable" in text:
        return text
    if rest <= 0:
        return f"{text} reached"
    if projection is not None and projection > rest:
        return f"estimate {projection:.2f} does not fit into the remaining {rest:.2f}: {text}"
    return ""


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
