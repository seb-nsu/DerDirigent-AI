"""Plan of a package: read and checked by the code (DI-80).

From planning level P2 on, a model writes the plan ``docs/planning/<package>-plan.md``. The code
checks its form before anything is built and reads from it what later gates need. What a plan says
stays data (DI-10): only the numbers F1 to F5 have an effect, and only as "a test must exist".

Review focus: the five inputs or failure modes that no task tests and that would most likely
hit a person using the result. Every case gets a test of its own; the evidence gate looks for it.

Idea from obra/superpowers (MIT), skills/writing-plans/SKILL.md, state 522986d; own text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

FOCUS_COUNT = 5
# Projects may write their plans in German as well.
FOCUS_HEADINGS = ("review focus", "prüffokus", "prueffokus")
FOCUS_LINE = re.compile(r"^\s*(?:[-*]\s+)?\**F(\d+)\**\s*[:.)]\**\s*(.*)$")
FEWER_LINE = re.compile(r"^\s*(?:[-*]\s+)?\**(?:Fewer|Weniger)\**\s*:\**\s*(.*)$", re.IGNORECASE)
ARROW = re.compile(r"->|→|=>")

ASSIGNMENT = """## Plan
Write the plan to {file}. The Dirigent checks its form in code; without it the stage starts again.

The plan has a section `## Review focus`: the five inputs or failure modes that the criteria imply but that no
task tests, the one most likely to hit a user first. One line each, with the input or condition and
the behavior a user would expect:

- F1: empty file -> message "nothing to import", exit code 0

If there are honestly fewer than five, add a line `- Fewer: <reason>`. Every line becomes a test."""


def path(package_id: str) -> str:
    return "docs/planning/" + re.sub(r"[^A-Za-z0-9_.-]+", "_", package_id) + "-plan.md"


def assignment(package_id: str) -> str:
    return ASSIGNMENT.replace("{file}", path(package_id))


@dataclass
class Plan:
    focus: list[str] = field(default_factory=list)
    defects: list[str] = field(default_factory=list)


def _section(text: str, headings: tuple[str, ...]) -> list[str] | None:
    """Lines below a heading of the second level, up to the next heading of the first or second level."""
    found: list[str] | None = None
    for line in text.splitlines():
        heading = re.match(r"^(#{1,2})\s+(.*?)\s*#*\s*$", line)
        if heading:
            if found is not None:
                break
            if len(heading.group(1)) == 2 and heading.group(2).strip().lower() in headings:
                found = []
        elif found is not None:
            found.append(line)
    return found


def _focus(text: str, plan: Plan) -> None:
    lines = _section(text, FOCUS_HEADINGS)
    if lines is None:
        plan.defects.append("section “## Review focus” is missing")
        return
    numbers: list[int] = []
    fewer = ""
    for line in lines:
        hit = FOCUS_LINE.match(line)
        if hit:
            numbers.append(int(hit.group(1)))
            plan.focus.append(hit.group(2).strip())
            parts = ARROW.split(hit.group(2), maxsplit=1)
            if len(parts) < 2 or not all(p.strip() for p in parts):
                plan.defects.append(f"review focus F{hit.group(1)}: write “input or condition -> expected behavior”")
            continue
        hit = FEWER_LINE.match(line)
        if hit:
            fewer = hit.group(1).strip()
    if numbers != list(range(1, len(numbers) + 1)):
        plan.defects.append("review focus: number the cases F1, F2, … without gaps")
    if len(numbers) > FOCUS_COUNT:
        plan.defects.append(f"review focus: {len(numbers)} cases; keep the {FOCUS_COUNT} most likely ones")
    elif len(numbers) < FOCUS_COUNT and not fewer:
        plan.defects.append(f"review focus: {len(numbers)} of {FOCUS_COUNT} cases; add the missing ones or a line “Fewer: <reason>”")


def read(text: str | None) -> Plan:
    plan = Plan()
    if not (text or "").strip():
        plan.defects.append("plan is missing or empty")
        return plan
    _focus(text or "", plan)
    return plan
