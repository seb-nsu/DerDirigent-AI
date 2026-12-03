"""Emergency stop (DI-11) and imprint outside the repository (DI-13).

The stop file lies in the Dirigent's folder, never in a work folder. It
is read in every cycle before every other check and directly before every handover
to an executor, and it holds across restarts. It is lifted
only by ``dirigent resume``, never by a scheduled run.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .common import DirigentError, home, json_read, json_write, lock, time_text
from .journal import START

if TYPE_CHECKING:
    from .project import Project

ALL = "_all"
# Before version 1.0 the stop lay in ``stopp/`` and the stop for all projects was ``_alle.json``
# (DI-79). A stop must never get lost in an update, so these files count as well.
OLD_FOLDER = "stopp"
OLD_ALL = "_alle"


def stop_file(name: str | None) -> Path:
    folder = home() / "stop"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{name or ALL}.json"


def _old_files(name: str | None) -> list[Path]:
    """Stop files under the names before version 1.0, for all projects or for one."""
    files = [home() / "stop" / f"{OLD_ALL}.json", home() / OLD_FOLDER / f"{OLD_ALL}.json"]
    if name:
        files.append(home() / OLD_FOLDER / f"{name}.json")
    return files


def stop_active(name: str) -> dict[str, Any] | None:
    """Reads the project's stop file and the one for all projects.

    An unreadable stop file counts as an active stop.
    """
    for path in (stop_file(ALL), stop_file(name), *_old_files(name)):
        if path.exists():
            try:
                return json_read(path, {}) or {"reason": "stop file empty"}
            except DirigentError:
                return {"reason": "stop file unreadable"}
    return None


def process_book(project: "Project"):
    from .executor.contract import ProcessBook

    return ProcessBook(project.home_dir / "processes")


def stop(projects: list["Project"], all_: bool, reason: str = "") -> list[dict[str, Any]]:
    """Writes the stop file and halts the running executors.

    Returns the processes that could not be halted.
    """
    from .executor.contract import halt

    entry = {"since": time_text(), "reason": reason or "dirigent stop", "pid": os.getpid()}
    if all_:
        json_write(stop_file(None), {**entry, "area": "all"})
    else:
        for project in projects:
            json_write(stop_file(project.name), {**entry, "area": project.name})
    not_halted = []
    for project in projects:
        running = process_book(project).running()
        packages = set()
        for process in running:
            if halt(int(process["pid"])):
                process_book(project).unregister(int(process["pid"]))
                packages.add(process.get("package"))
            else:
                not_halted.append({"project": project.name, **process})
        project.event("stop", area="all" if all_ else project.name, reason=entry["reason"])
        state = project.state()
        for package_id, package in state["packages"].items():
            if (package["open_steps"] or package_id in packages) and not package["waits"]:
                project.event("hold", package=package_id, reason="stop",
                                 text="emergency stop", needs="dirigent resume, then dirigent approve")
    return not_halted


def lift(projects: list["Project"], all_: bool) -> None:
    if os.environ.get("DIRIGENT_UNATTENDED") or os.environ.get("DIRIGENT_UNBEAUFSICHTIGT"):
        raise DirigentError("An unattended run may not lift the stop")
    if all_:
        stop_file(None).unlink(missing_ok=True)
        for path in _old_files(None):
            path.unlink(missing_ok=True)
    for project in projects:
        stop_file(project.name).unlink(missing_ok=True)
        (home() / OLD_FOLDER / f"{project.name}.json").unlink(missing_ok=True)
        project.event("stop_lifted", area="all" if all_ else project.name)


# --- Imprint ----------------------------------------------------------------


def _imprint_path(project: "Project") -> Path:
    return project.home_dir / "imprint.json"


def _from_events(events: list[dict[str, Any]]) -> dict[str, Any]:
    from .state import fold

    state = fold(events)
    return {
        "journal_hash": state["last_hash"] or START,
        "approvals": state["approvals"],
        "last_stop": (state["stop"] or {}).get("since"),
    }


def imprint_compute(project: "Project") -> dict[str, Any]:
    return _from_events(project.journal.read())


def imprint_write(project: "Project") -> None:
    json_write(_imprint_path(project), {**imprint_compute(project), "previously": None})


def imprint_preflight(project: "Project", so_far: list[dict[str, Any]], new: list[dict[str, Any]]) -> None:
    """Writes the imprint of the snapshot after appending, before appending.
    If the process dies in between, the imprint matches the old snapshot (``previously``)."""
    json_write(_imprint_path(project), {**_from_events(so_far + new),
                                            "previously": so_far[-1]["hash"] if so_far else START})


def imprint_verify(project: "Project") -> str | None:
    """Compares journal and imprint. Returns the reason if they differ.

    Reads both under the journal lock: if a second process
    (say in a wave) is writing imprint and journal right now, you would otherwise see a
    half-written snapshot."""
    with lock(project.journal.lock_path):
        stored = json_read(_imprint_path(project), None)
        current = imprint_compute(project)
    if stored is None:
        if current["journal_hash"] != START:
            return "no imprint present although the journal has entries"
        return None
    if stored.get("previously") and current["journal_hash"] == stored["previously"]:
        return None  # Aborted between imprint and appending: nothing foreign in the journal
    differences = [k for k in current if current[k] != stored.get(k)]
    if differences:
        return "imprint differs: " + ", ".join(differences)
    return None
