"""Waves: several packages at the same time when their areas do not touch.

A package names in the backlog column ``area`` the paths in which it
works (say ``src/billing/**, tests/billing/**``). ``dirigent wave``
takes startable packages whose areas do not overlap and starts
a separate ``dirigent run`` process for each. Every package has
its own work folder, branch and run lock anyway; every process writes the journal
under the same lock.

The overlap check is coarse on purpose: it compares the fixed
start of every pattern up to the first wildcard. ``src/a/**`` and ``src/ab.py``
therefore count as overlapping. A package without ``area`` never runs in
a wave. What a package changes outside its area, the
Dirigent discards in the step.

Idea taken from openrig (``sdlc-conventions``, parallel slices with
separate paths, Apache-2.0), rewritten.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from .common import path_normal

if TYPE_CHECKING:  # pragma: no cover
    from .backlog import Package
    from .machine import Machine

STANDARD_PACKAGES = 3


def prefix(pattern: str) -> str:
    """Fixed start of a pattern up to the first wildcard."""
    pattern = path_normal(pattern)
    for i, chars in enumerate(pattern):
        if chars in "*?[":
            return pattern[:i]
    return pattern


def overlap(a: list[str], b: list[str]) -> bool:
    for x in a:
        for y in b:
            px, py = prefix(x), prefix(y)
            if px.startswith(py) or py.startswith(px):
                return True
    return False


def select(machine: "Machine", at_most: int = STANDARD_PACKAGES) -> tuple[list["Package"], list[str]]:
    """Startable packages with separate areas, in backlog order.

    Returns the selection and, per skipped package, a line with the reason."""
    state = machine.state()
    all_ = machine.packages()
    chosen: list[Package] = []
    skipped: list[str] = []
    for package in sorted(all_, key=lambda p: 0 if p.target else 1):
        ok, reason = machine.startable(package, state, all_)
        if not ok:
            continue
        if not package.area:
            skipped.append(f"{package.id}: no area in the backlog")
            continue
        other = next((g for g in chosen if overlap(package.area, g.area)), None)
        if other:
            skipped.append(f"{package.id}: area overlaps with {other.id}")
            continue
        if len(chosen) >= at_most:
            skipped.append(f"{package.id}: wave full ({at_most})")
            continue
        chosen.append(package)
    return chosen, skipped


def _process(command: list[str]) -> subprocess.Popen:
    environment = dict(os.environ)
    root = str(Path(__file__).resolve().parent.parent)
    environment["PYTHONPATH"] = root + (os.pathsep + environment["PYTHONPATH"] if environment.get("PYTHONPATH") else "")
    return subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=environment)


def start(machine: "Machine", packages: list["Package"], extra: list[str] | None = None,
            process: Callable[[list[str]], Any] = _process) -> dict[str, dict[str, Any]]:
    """Starts a run as a separate process per package and waits for all."""
    running = {}
    for package in packages:
        command = [sys.executable, "-m", "dirigent", "run", machine.project.name, package.id, *(extra or [])]
        running[package.id] = process(command)
    results: dict[str, dict[str, Any]] = {}
    for package_id, p in running.items():
        output, _ = p.communicate()
        lines = [z for z in (output or "").splitlines() if z.strip()]
        results[package_id] = {"code": p.returncode, "output": lines[-1][:300] if lines else ""}
    machine.e("wave", packages=[p.id for p in packages], results=results)
    return results
