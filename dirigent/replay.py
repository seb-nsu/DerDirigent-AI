"""Replaying a run from the journal (DI-77).

``dirigent replay <project> <package>`` builds a script for the mock from the journal:
files of every step from its commit, verdicts, findings and reasoning from
the analysis, executor failures as status. Then the same package runs in a
copy of the repository with its own home folder against the mock, without a model, without a remote
and without notification. The path up to the first hold is compared: stages,
steps with status and verdict, reason of the halt. This shows, after a change to the
Dirigent or the playbook, whether a recorded run still takes the same path.

Limits: the command does not replay your decisions (approvals); it ends at the
first hold. Discarded steps have no commit and come back without files.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import gitops
from .common import DirigentError

if TYPE_CHECKING:
    from .machine import Machine

FAILURE_STATUS = {"error", "aborted", "usage_limit", "limited", "loop"}


def _role(role: str) -> str:
    return str(role or "").split("#", 1)[0]


def script(machine: "Machine", package_id: str) -> dict[str, Any]:
    """Script for the mock from the package's finished steps, in their order."""
    repo = machine.project.path
    steps: dict[str, list[dict[str, Any]]] = {}
    for e in machine.events():
        if e.get("package") != package_id or e["kind"] != "step_finished" or e.get("status") == "waits":
            continue
        action: dict[str, Any] = {"cost": (e.get("cost") or {}).get("amount", 0.0)}
        if e.get("status") in FAILURE_STATUS:
            action.update(status=e["status"], reason=str(e.get("reason") or "")[:300])
        else:
            files, delete = {}, []
            if e.get("commit"):
                for path in e.get("paths") or []:
                    content = gitops.file_in_snapshot(repo, e["commit"], path)
                    if content is None:
                        delete.append(path)
                    else:
                        files[path] = content
            action.update(files=files, delete=delete)
            analysis = e.get("analysis") or {}
            if analysis:
                action.update(verdict=analysis.get("verdict"), findings=analysis.get("findings") or [],
                              reasoning=analysis.get("reasoning") or {})
        steps.setdefault(f"{e['stage']}.{_role(e.get('role'))}", []).append(action)
    return {"steps": steps, "cost": 0.0}


def trace(events: list[dict[str, Any]], package_id: str) -> list[str]:
    """Path of the package up to and including the first hold, without times, cost and commits."""
    lines: list[str] = []
    for e in events:
        if e.get("package") != package_id:
            continue
        if e["kind"] == "stage_reached":
            lines.append(f"stage {e['stage']}")
        elif e["kind"] == "step_finished":
            verdict = (e.get("analysis") or {}).get("verdict")
            lines.append(f"step {e['stage']}/{_role(e.get('role'))}: {e.get('status')}"
                          + (f", verdict {verdict}" if verdict else ""))
        elif e["kind"] == "evidence":
            lines.append(f"evidence {e.get('evidence_kind')}: {e.get('result')}")
        elif e["kind"] == "rework":
            lines.append(f"back to {e.get('target')} after {e.get('check')}")
        elif e["kind"] == "hold":
            lines.append(f"hold {e.get('reason')}")
            break
    # Parallel steps of a stage finish in any order: sort per block.
    ordered: list[str] = []
    block: list[str] = []
    for line in lines + [""]:
        stage = line.split("/", 1)[0] if line.startswith("step ") else None
        if block and (stage is None or not block[0].startswith(stage + "/")):
            ordered += sorted(block)
            block = []
        if stage:
            block.append(line)
        elif line:
            ordered.append(line)
    return ordered


def _base(machine: "Machine", package_id: str) -> str:
    for e in machine.events():
        if e.get("package") == package_id and e["kind"] == "step_started" and e.get("base"):
            return str(e["base"])
    raise DirigentError(f"The journal has no step for {package_id}; nothing to replay")


def replay(machine: "Machine", package_id: str, folder: Path | None = None) -> dict[str, Any]:
    from .executor import Mock, Directory
    from .executor import FACTORIES
    from .machine import Machine, Options
    from .project import Project, register

    original = trace(machine.events(), package_id)
    book = script(machine, package_id)
    base = _base(machine, package_id)
    project = machine.project
    work = Path(folder or tempfile.mkdtemp(prefix="dirigent-replay-"))
    copy = work / "project"
    if copy.exists():
        raise DirigentError(f"{copy} already exists; choose another folder")
    work.mkdir(parents=True, exist_ok=True)
    gitops.git(work, "clone", "-q", "--no-hardlinks", str(project.path), str(copy))
    gitops.git(copy, "remote", "remove", "origin")  # no push, no pull request to the outside
    gitops.git(copy, "checkout", "-q", "-B", project.main_branch, base)
    previously = os.environ.get("DIRIGENT_HOME")
    os.environ["DIRIGENT_HOME"] = str(work / "home")
    try:
        register(project.name, copy, dict(project.specs.get("budget") or {}) or None)
        mock = Mock(book)
        names = set(FACTORIES) | {e.executor for e in machine.catalog.entries}
        new = Machine(Project.load(project.name), directory=Directory({n: mock for n in names}),
                       options=Options())
        result = new.run(package_id)
        replayed = trace(new.events(), package_id)
    finally:
        if previously is None:
            os.environ.pop("DIRIGENT_HOME", None)
        else:
            os.environ["DIRIGENT_HOME"] = previously
    deviation = next((i for i, (a, b) in enumerate(zip(original, replayed)) if a != b), None)
    if deviation is None and len(original) != len(replayed):
        deviation = min(len(original), len(replayed))
    return {"package": package_id, "equal": deviation is None, "deviation": deviation, "original": original,
            "replayed": replayed, "result": result.result, "folder": str(work)}


def text(report: dict[str, Any]) -> str:
    lines = [f"# Replayed: {report['package']}", ""]
    if report["equal"]:
        lines.append(f"Same path in {len(report['original'])} entries up to the first hold.")
    else:
        i = report["deviation"]
        a = report["original"][i] if i < len(report["original"]) else "(end)"
        b = report["replayed"][i] if i < len(report["replayed"]) else "(end)"
        lines += [f"Deviation at entry {i + 1}:", f"- recorded: {a}", f"- replayed: {b}"]
    lines += ["", f"Copy and journal of the replay: {report['folder']}"]
    return "\n".join(lines) + "\n"
