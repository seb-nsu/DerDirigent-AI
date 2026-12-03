"""Schedule: unattended runs at night, the report is there in the morning.

``dirigent night`` is meant for a system scheduler (cron,
Task Scheduler on Windows). Per registered project:

1. Check the stop; an active emergency stop skips the project.
2. If set up, read approvals back from the GitHub project (DI-03).
3. Run packages unattended until none is startable any more or
   a limit is reached: ``schedule.packages`` per night, maximum duration and
   daily budget from the approval envelope. Without an envelope nothing starts (DI-17).
4. Daily report to ``docs/flow/reports/<date>.md`` and, if set up,
   mirror the state into the GitHub project.

At the end the overview ``board.html`` in the Dirigent's folder is
rewritten. The run sets ``DIRIGENT_UNATTENDED`` and therefore may not lift the emergency stop.
A lock prevents two night runs at the same time.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

from . import board as board_module
from . import notification, report
from .common import DirigentError, home, now, json_write, lock, text_write, time_text
from .envelope import load as envelope_load
from .machine import Machine, Options
from .project import Project, directory as project_directory
from .stop import stop_active

MARK = "# dirigent-night"
OLD_MARK = "# dirigent-nacht"  # written before version 1.0
TASK = "Dirigent-Night"
OLD_TASK = "Dirigent-Nacht"
END = ("no_package", "stopped", "obstacle", "limited")


def _today_printed(machine: Machine) -> float:
    begin = time_text(now().replace(hour=0, minute=0, second=0))
    total = 0.0
    for e in machine.events():
        if e["kind"] == "step_finished" and e["time"] >= begin:
            total += float((e.get("cost") or {}).get("amount") or 0)
    return total


def project_night(project: Project, directory=None, packages: int | None = None, runner=None) -> dict[str, Any]:
    begin = now()
    line: dict[str, Any] = {"project": project.name, "runs": [], "messages": []}
    if stop_active(project.name):
        line["result"] = "stopped"
        line["messages"].append("emergency stop active; nothing started")
        return line
    settings = project.settings_main_branch()
    plan = settings.get("schedule") or {}
    if plan.get("off"):
        line["result"] = "off"
        return line
    envelope, _, error = envelope_load(project.name)
    if envelope is None or error:
        line["result"] = "no envelope"
        line["messages"].append("Without a valid approval envelope no unattended run starts: "
                                  + "; ".join(error or ["envelope missing"]))
        return line
    machine = Machine(project, directory=directory, options=Options(unattended=True))

    mirror_settings = settings.get("mirror") or {}
    mirror = None
    if mirror_settings.get("read_back") or plan.get("mirroring"):
        from .mirror import gh_runner, mirror_build

        try:
            mirror = mirror_build(machine, runner=runner or gh_runner)
        except DirigentError as error:
            line["messages"].append(f"mirror: {error}")
    if mirror is not None and mirror_settings.get("read_back"):
        try:
            back = mirror.read_back()
            line["read_back_done"] = back
        except DirigentError as error:
            line["messages"].append(f"read back: {error}")

    limit = int(packages or plan.get("packages") or 3)
    end = begin + timedelta(minutes=float(envelope.get("max_duration_minutes") or 60))
    daily_budget = envelope.get("budget_day")
    seen: list[str] = []
    line["result"] = "done"
    while len(line["runs"]) < limit:
        if now() >= end:
            line["messages"].append("maximum duration of the envelope reached; no further package started")
            break
        if daily_budget is not None and _today_printed(machine) >= float(daily_budget):
            line["messages"].append(f"daily budget of the envelope ({daily_budget}) reached; no further package started")
            break
        result = machine.run()
        line["runs"].append({"package": result.package, "result": result.result, "reason": result.text})
        if result.result in END or not result.package or result.package in seen:
            if result.result not in ("no_package",):
                line["result"] = result.result
            break
        seen.append(result.package)

    try:
        line["reminders"] = notification.remind(machine)
    except DirigentError as error:
        line["messages"].append(f"reminders: {error}")
    if mirror is not None and plan.get("mirroring"):
        line["mirror"] = mirror.execute().get("result")
    path = project.store / "reports" / f"{begin.date().isoformat()}.md"
    text_write(path, report.daily_report(machine, time_text(begin - timedelta(hours=24))))
    line["report"] = str(path)
    return line


def night_run(names: list[str] | None = None, directory=None, packages: int | None = None, runner=None) -> list[dict[str, Any]]:
    previously = os.environ.get("DIRIGENT_UNATTENDED")
    os.environ["DIRIGENT_UNATTENDED"] = "1"
    try:
        try:
            with lock(home() / "night_run.lock", wait=0):
                lines = []
                for name in names or list(project_directory()):
                    try:
                        lines.append(project_night(Project.load(name), directory, packages, runner))
                    except DirigentError as error:
                        lines.append({"project": name, "result": "error", "runs": [], "messages": [str(error)]})
                machines = [Machine(Project.load(z["project"])) for z in lines if z["result"] != "error"]
                if machines:
                    text_write(home() / "board.html", board_module.generate(machines))
                json_write(home() / "night_run" / "last.json", {"time": time_text(), "projects": lines})
                return lines
        except DirigentError as error:
            if str(error).startswith("lock "):
                return [{"project": "*", "result": "already running", "runs": [], "messages": [str(error)]}]
            raise
    finally:
        if previously is None:
            os.environ.pop("DIRIGENT_UNATTENDED", None)
        else:
            os.environ["DIRIGENT_UNATTENDED"] = previously


def text(lines: list[dict[str, Any]]) -> str:
    off = []
    for z in lines:
        off.append(f"{z['project']}: {z['result']}")
        for run in z["runs"]:
            off.append(f"  {run['package'] or '-'}: {run['result']} ({run['reason']})")
        for message in z["messages"]:
            off.append(f"  ! {message}")
        if z.get("report"):
            off.append(f"  report: {z['report']}")
    return "\n".join(off)


# --- Setup ----------------------------------------------------------------------


def _time_of_day(value: str) -> tuple[int, int]:
    try:
        hour, minute = (int(t) for t in value.split(":"))
    except ValueError as error:
        raise DirigentError(f"time {value!r} not in the format HH:MM") from error
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise DirigentError(f"time {value!r} does not exist")
    return hour, minute


def command() -> list[str]:
    return [sys.executable, "-m", "dirigent", "night"]


def cron_line(time_of_day: str) -> str:
    hour, minute = _time_of_day(time_of_day)
    log = home() / "night_run" / "night.log"
    environment = f"DIRIGENT_HOME={shlex.quote(str(home()))}"
    return f"{minute} {hour} * * * {environment} {shlex.join(command())} >> {shlex.quote(str(log))} 2>&1 {MARK}"


def crontab_merge(old: str, line: str | None) -> str:
    """Replaces its own line (recognizable by the marker) and leaves everything else."""
    lines = [z for z in old.splitlines() if not z.rstrip().endswith((MARK, OLD_MARK))]
    if line:
        lines.append(line)
    return "\n".join(lines) + ("\n" if lines else "")


def schtasks_command(time_of_day: str) -> list[str]:
    _time_of_day(time_of_day)
    return ["schtasks", "/Create", "/F", "/SC", "DAILY", "/ST", time_of_day, "/TN", TASK,
            "/TR", subprocess.list2cmdline(command())]


def setup(time_of_day: str, remove: bool = False, execute: bool = False) -> str:
    """Returns what will be set up; with ``execute`` it is entered."""
    if sys.platform == "win32":
        arguments = ["schtasks", "/Delete", "/F", "/TN", TASK] if remove else schtasks_command(time_of_day)
        if execute:
            # The task had a German name before version 1.0; remove it so it does not run twice.
            subprocess.run(["schtasks", "/Delete", "/F", "/TN", OLD_TASK], capture_output=True, text=True)
            run = subprocess.run(arguments, capture_output=True, text=True)
            if run.returncode != 0:
                raise DirigentError(f"schtasks: {run.stderr.strip() or run.stdout.strip()}")
        return subprocess.list2cmdline(arguments)
    line = None if remove else cron_line(time_of_day)
    if execute:
        if not shutil.which("crontab"):
            raise DirigentError("crontab not found; enter the line by hand")
        Path(home() / "night_run").mkdir(parents=True, exist_ok=True)
        old = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
        new = crontab_merge(old.stdout if old.returncode == 0 else "", line)
        run = subprocess.run(["crontab", "-"], input=new, capture_output=True, text=True)
        if run.returncode != 0:
            raise DirigentError(f"crontab: {run.stderr.strip()}")
    return line or f"entry with {MARK} removed"


def next_run(time_of_day: str) -> str:
    hour, minute = _time_of_day(time_of_day)
    now_ = now()
    target = now_.replace(hour=hour, minute=minute, second=0)
    if target <= now_:
        target += timedelta(days=1)
    return time_text(target)

