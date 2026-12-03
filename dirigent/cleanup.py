"""Cleaning up work folders (DI-20).

Only removed after your confirmation and only what is contained in the main branch,
clean and without a running executor. Never forced; branches stay. Checked again
directly before removal. An unknown value never makes a folder
removable.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import gitops
from .common import home

if TYPE_CHECKING:
    from .machine import Machine


def _rate(machine: "Machine", folder: Path) -> dict[str, Any]:
    project = machine.project
    entry: dict[str, Any] = {"folder": str(folder), "package": folder.name, "removable": False, "reason": ""}
    try:
        head = gitops.commit_of(folder)
        if head is None:
            entry["reason"] = "stays: snapshot unknown"
            return entry
        running = [p for p in machine.book.running() if Path(p.get("workdir", "")) == folder]
        if running:
            entry["reason"] = "stays: executor running (process " + ", ".join(str(p["pid"]) for p in running) + ")"
            return entry
        ps = machine.state()["packages"].get(folder.name)
        if ps and ps["open_steps"]:
            entry["reason"] = "stays: open step in the journal"
            return entry
        if not gitops.is_tidy(folder):
            entry["reason"] = "stays: not clean (uncommitted changes)"
            return entry
        if not gitops.is_contained(project.path, head, project.main_branch):
            entry["reason"] = f"stays: snapshot not contained in {project.main_branch}"
            return entry
    except Exception as error:  # noqa: BLE001 - unknown means never removable
        entry["reason"] = f"stays: unknown ({error})"
        return entry
    entry["removable"] = True
    entry["reason"] = f"removable: contained in {project.main_branch}, clean, no executor"
    return entry


def listing(machine: "Machine") -> list[dict[str, Any]]:
    base = (home() / "workdir" / machine.project.name).resolve()
    result = []
    for tree in gitops.worktrees(machine.project.path):
        folder = Path(tree.get("worktree", "")).resolve()
        if folder.parent != base or folder.name.startswith("_"):
            continue
        result.append(_rate(machine, folder))
    return result


def remove(machine: "Machine", folder: list[str]) -> list[str]:
    messages = []
    for path in folder:
        new = _rate(machine, Path(path))  # check again directly before removal
        if not new["removable"]:
            messages.append(f"{path}: {new['reason']}")
            continue
        try:
            gitops.worktree_remove(machine.project.path, Path(path))
            messages.append(f"{path}: removed (branch stays)")
        except Exception as error:  # noqa: BLE001
            messages.append(f"{path}: not removed ({error})")
    return messages
