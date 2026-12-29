"""Plan of a package: read and checked by the code (DI-80).

From planning level P2 on, a model writes the plan ``docs/planning/<package>-plan.md``. The code
checks its form before anything is built and reads from it what later gates need. What a plan says
stays data (DI-10): only the numbers F1 to F5 have an effect, and only as "a test must exist".

Review focus: the five inputs or failure modes that no task tests and that would most likely
hit a person using the result. Every case gets a test of its own; the evidence gate looks for it.

Tasks (DI-81): every task names what it gets and what it delivers, with exact names in backticks. The
code compares them: a name a task gets must come from an earlier task or already exist in the project.

Ideas from obra/superpowers (MIT), skills/writing-plans/SKILL.md, state 522986d; own text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

FOCUS_COUNT = 5
# Projects may write their plans in German as well.
FOCUS_HEADINGS = ("review focus", "prüffokus", "prueffokus")
FOCUS_LINE = re.compile(r"^\s*(?:[-*]\s+)?\**F(\d+)\**\s*[:.)]\**\s*(.*)$")
FEWER_LINE = re.compile(r"^\s*(?:[-*]\s+)?\**(?:Fewer|Weniger)\**\s*:\**\s*(.*)$", re.IGNORECASE)
TASK_HEADING = re.compile(r"^###\s+(?:Task|Aufgabe)\s+(\d+)\b\s*[:.–-]?\s*(.*)$", re.IGNORECASE)
LABEL = re.compile(r"^\s*[-*]\s+\**([A-Za-zÄÖÜäöüß ]+?)\**\s*:\**\s*(.*)$")
GETS = ("gets", "bekommt")
DELIVERS = ("delivers", "liefert")
NOTHING = re.compile(r"^(nothing|none|nichts)\b", re.IGNORECASE)
ARROW = re.compile(r"->|→|=>")

ASSIGNMENT = """## Plan
Write the plan to {file}. The Dirigent checks its form in code; without it the stage starts again.

The plan splits the work into tasks. Every task names what it gets and what it delivers, with the exact names
and signatures in backticks. A task gets only names an earlier task delivers or that already exist in the project
(not those of the standard library); otherwise write `nothing`:

### Task 1: read the file
- Gets: nothing
- Delivers: `read_rows(path: Path) -> list[Row]` in `src/reader.py`

### Task 2: import
- Gets: `read_rows(path: Path) -> list[Row]`
- Delivers: `import_file(path: Path) -> int`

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
class Task:
    number: int
    title: str
    gets: list[str] = field(default_factory=list)
    delivers: list[str] = field(default_factory=list)


@dataclass
class Plan:
    tasks: list[Task] = field(default_factory=list)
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


def _name(signature: str) -> str:
    """The bare name of a signature: ``Reader.rows(path) -> list`` becomes ``Reader.rows``."""
    return re.split(r"[(\s:=]", signature.strip(), maxsplit=1)[0]


def _tasks(text: str, plan: Plan) -> None:
    fields: dict[str, str] = {}
    blocks: list[tuple[Task, dict[str, str]]] = []
    current = None
    for line in text.splitlines():
        heading = TASK_HEADING.match(line)
        if heading:
            fields, current = {}, None
            blocks.append((Task(int(heading.group(1)), heading.group(2).strip()), fields))
            continue
        if re.match(r"^#{1,3}\s", line):
            fields, current = {}, None  # another section: its lines belong to no task
            continue
        label = LABEL.match(line)
        if label:
            word = label.group(1).strip().lower()
            current = "gets" if word in GETS else "delivers" if word in DELIVERS else None
            if current:
                fields[current] = label.group(2).strip()
        elif current and line.strip():
            fields[current] += "\n" + line.strip()
        else:
            current = None
    if not blocks:
        plan.defects.append("no task: write “### Task 1: …” with “- Gets:” and “- Delivers:”")
    for task, values in blocks:
        for key, label in (("gets", "Gets"), ("delivers", "Delivers")):
            value = values.get(key)
            names = re.findall(r"`([^`]+)`", value or "")
            setattr(task, key, names)
            if value is None:
                plan.defects.append(f"task {task.number}: line “- {label}:” is missing")
            elif not names and not (key == "gets" and NOTHING.match(value)):
                plan.defects.append(f"task {task.number}: {label} names nothing exact; write the names in backticks")
        plan.tasks.append(task)
    if [t.number for t in plan.tasks] != list(range(1, len(plan.tasks) + 1)):
        plan.defects.append("tasks: number them 1, 2, … without gaps")


def _handovers(plan: Plan, exists: Callable[[str], bool]) -> None:
    """Compares what a task gets with what earlier tasks deliver."""
    delivered: dict[str, str] = {}
    for task in plan.tasks:
        for signature in task.gets:
            name = _name(signature)
            earlier = delivered.get(name)
            if earlier is None:
                later = next((t.number for t in plan.tasks if t.number >= task.number
                              and name in map(_name, t.delivers)), None)
                if later is not None:
                    plan.defects.append(f"task {task.number} gets `{name}`, but only task {later} delivers it")
                elif not exists(name):
                    plan.defects.append(f"task {task.number} gets `{name}`, but no earlier task delivers it and it does "
                                        "not exist in the project")
            elif "(" in signature and "(" in earlier and re.sub(r"\s", "", signature) != re.sub(r"\s", "", earlier):
                plan.defects.append(f"task {task.number} gets `{signature}`, but `{earlier}` is delivered")
        for signature in task.delivers:
            delivered[_name(signature)] = signature


def read(text: str | None, exists: Callable[[str], bool] = lambda name: False) -> Plan:
    plan = Plan()
    if not (text or "").strip():
        plan.defects.append("plan is missing or empty")
        return plan
    _tasks(text or "", plan)
    _handovers(plan, exists)
    _focus(text or "", plan)
    return plan
