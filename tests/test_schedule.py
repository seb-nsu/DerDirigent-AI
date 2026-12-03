"""Nightly unattended runs with a daily report."""

from __future__ import annotations

import json
import sys

from conftest import script_good

from dirigent import envelope, stop, schedule
from dirigent.executor import Mock, Directory
from dirigent.common import home
from dirigent.project import Project


def _envelope(**change):
    data = {"stages": ["review", "acceptance", "tests", "implementation"], "paths": ["**"], "net_targets": [], "repositories": ["demo"],
             "environment": [], "budget_total": 5, "budget_day": 5, "max_duration_minutes": 60, "parallel": 1,
             "check_commands": [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]],
             "isolation": {"kind": "none", "reasoning": "Test mit Attrappe, kein Netz nötig"}}
    data.update(change)
    path = envelope.path("demo")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def _directory():
    script = script_good()
    for listing in script["steps"].values():
        for action in listing:
            action.setdefault("commands", ["python -m pytest -q"])
    return Directory({"mock": Mock(script)})


def test_without_envelope_starts_nothing(project):
    lines = schedule.night_run(["demo"], directory=_directory())
    assert lines[0]["result"] == "no envelope" and not lines[0]["runs"]
    assert not any(e["kind"] == "run_started" for e in project.journal.read())


def test_night_run_with_report_and_board(project):
    _envelope()
    lines = schedule.night_run(["demo"], directory=_directory())
    line = lines[0]
    assert line["runs"][0]["package"] == "P-001" and line["runs"][0]["result"] == "waits", line
    assert Project.load("demo").state()["packages"]["P-001"]["waits"]["reason"] == "acceptance_confirm", line
    started = [e for e in project.journal.read() if e["kind"] == "run_started"]
    assert started and started[0].get("envelope_hash")
    report = open(line["report"], encoding="utf-8").read()
    assert report.startswith("# Daily report demo")
    assert (home() / "board.html").exists()
    assert json.loads((home() / "night_run" / "last.json").read_text())["projects"][0]["project"] == "demo"
    import os
    assert "DIRIGENT_UNATTENDED" not in os.environ


def test_limit_per_night(project):
    _envelope()
    lines = schedule.night_run(["demo"], directory=_directory(), packages=1)
    assert len(lines[0]["runs"]) == 1


def test_not_off_skips_project(project):
    _envelope()
    stop.stop([Project.load("demo")], all_=False, reason="test")
    lines = schedule.night_run(["demo"], directory=_directory())
    assert lines[0]["result"] == "stopped" and not lines[0]["runs"]


def test_daily_budget_the_envelope(project):
    _envelope(budget_day=0)
    lines = schedule.night_run(["demo"], directory=_directory())
    assert not lines[0]["runs"] and "daily budget" in lines[0]["messages"][0]


def test_second_night_run_concurrent_becomes_refused(project):
    from dirigent.common import lock
    with lock(home() / "night_run.lock"):
        # The lock belongs to this process, which is alive: a second run does not wait.
        lines = schedule.night_run(["demo"], directory=_directory())
    assert lines[0]["result"] == "already running"


def test_crontab_replaced_only_the_own_line():
    old = "0 1 * * * backup\n5 2 * * * alt " + schedule.MARK + "\n"
    new = schedule.crontab_merge(old, schedule.cron_line("03:15"))
    lines = new.splitlines()
    assert lines[0] == "0 1 * * * backup" and len(lines) == 2
    assert lines[1].startswith("15 3 * * * DIRIGENT_HOME=") and lines[1].endswith(schedule.MARK)
    assert "-m dirigent night" in lines[1]
    assert schedule.crontab_merge(new, None) == "0 1 * * * backup\n"


def test_schtasks_and_wrong_time_of_day():
    import pytest
    from dirigent.common import DirigentError
    command = schedule.schtasks_command("02:30")
    assert command[:2] == ["schtasks", "/Create"] and "02:30" in command and schedule.TASK in command
    with pytest.raises(DirigentError):
        schedule.cron_line("25:00")
