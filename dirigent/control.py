"""Shared building blocks for the command line and the overview: plan and preflight check as text lines, run in the background.

The commands ``dirigent plan`` and ``dirigent ready`` and the buttons of the overview (``dirigent overview``) thus show
the same. Nothing here decides by itself; it only calls the machine.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from .common import home, now
from .preflight import verify as preflight_verify

if TYPE_CHECKING:
    from .backlog import Package
    from .machine import Machine


CHARS = {"ok": "✓", "warning": "!", "obstacle": "✗"}


def plan_lines(machine: "Machine", package: "Package") -> list[str]:
    """Stages, roles, tiers, models and estimated cost; starts nothing."""
    b = machine.budget()
    lines = [f"Plan {package.id}: {package.story}",
              f"Size {package.size or 'missing'}, risk {package.risk or 'missing'}, strictness {machine.strictness()}, "
              f"budget per run {b.run_amount if b.run_amount is not None else 'no budget'} {b.unit}"]
    total, unknown = 0.0, 0
    for z in machine.plan(package):
        if z["type"] in ("execution", "verdict", "swarm"):
            projection = "unknown" if z["projection"] is None else f"{z['projection']:.2f}"
            if z["projection"] is None:
                unknown += 1
            else:
                total += z["projection"]
            notice = (" [" + "; ".join(z["notices"]) + "]") if z["notices"] else ""
            lines.append(f"  {z['stage']:<12} {z['role']:<16} {z['executor']:<12} {z['model']:<24} {z['reason']}, "
                          f"strictness {z['strictness']}, cost {projection}{'' if z['available'] else ' NOT AVAILABLE'}{notice}")
        else:
            lines.append(f"  {z['stage']:<12} {'':<16} {z['executor']}")
    lines.append(f"Estimate: {total:.2f} {b.unit}" + (f" plus {unknown} step(s) without an estimate" if unknown else ""))
    lines.append("Nothing was started.")
    return lines


def preflight_lines(machine: "Machine", package: "Package | None", check_command: bool = True) -> tuple[list[str], list[str]]:
    """Preflight check as lines (✓ ! ✗) and the list of obstacles; writes the obstacles like ``ready``."""
    findings = preflight_verify(machine, package, check_command_execute=check_command)
    obstacles = [b["text"] for b in findings if b["result"] == "obstacle"]
    machine.project.obstacles_write(obstacles)
    lines = [f"{CHARS[b['result']]} {b['check']}: {b['text']}" for b in findings]
    lines.append("ready" if not obstacles
                  else f"not ready: {len(obstacles)} obstacle(s) in {machine.project.obstacles}")
    return lines, obstacles


def run_in_background(project: str, package: str | None = None) -> Path:
    """Starts ``dirigent run`` as a separate process (the overview does not wait) and returns the log file."""
    folder = home() / "overview-runs"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = now().strftime("%Y%m%d-%H%M%S")
    log = folder / f"{project}-{stamp}.log"
    command = [sys.executable, "-m", "dirigent", "run", project] + ([package] if package else [])
    with log.open("w", encoding="utf-8") as target:
        subprocess.Popen(command, stdout=target, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,  # noqa: S603
                         start_new_session=True)
    return log
