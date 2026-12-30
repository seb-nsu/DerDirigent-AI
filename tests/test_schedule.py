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


def _spent(project):
    return round(sum(e["cost"]["amount"] for e in project.journal.read() if e["kind"] == "step_finished"), 6)


def _steps(project):
    return sum(e["kind"] == "step_started" for e in project.journal.read())


def test_total_budget_ends_the_run_between_two_steps(project):
    # Every step costs 0.01; without the limit P-001 needs more than two steps.
    _envelope(budget_total=0.02)
    line = schedule.night_run(["demo"], directory=_directory())[0]
    waits = Project.load("demo").state()["packages"]["P-001"]["waits"]
    assert waits["reason"] == "budget" and "total budget of the envelope (0.02) reached" in waits["text"], line
    assert _steps(project) == 2 and _spent(project) == 0.02


def test_daily_budget_ends_the_run_between_two_steps(project):
    _envelope(budget_day=0.02)
    schedule.night_run(["demo"], directory=_directory())
    waits = Project.load("demo").state()["packages"]["P-001"]["waits"]
    assert "daily budget of the envelope (0.02) reached" in waits["text"] and _steps(project) == 2


def test_total_budget_counts_over_several_nights(project):
    from datetime import timedelta
    from dirigent.common import now, set_clock
    begin = now()
    _envelope(budget_total=0.02)
    set_clock(begin)
    try:
        schedule.night_run(["demo"], directory=_directory())
        set_clock(begin + timedelta(days=2))
        line = schedule.night_run(["demo"], directory=_directory())[0]
        assert not line["runs"] and "total budget" in line["messages"][0], line
        # A changed envelope is a new approval: the total counts from zero again.
        before = _steps(project)
        _envelope(budget_total=0.03)
        line = schedule.night_run(["demo"], directory=_directory())[0]
        assert line["runs"] and _steps(project) == before + 3, line
    finally:
        set_clock(None)


def test_total_budget_ignores_attended_runs(project, machine):
    machine().run("P-001")
    assert _spent(project) > 0.02
    before = _steps(project)
    _envelope(budget_total=0.02)
    line = schedule.night_run(["demo"], directory=_directory())[0]
    assert line["runs"] and _steps(project) == before + 2, line


def test_step_without_known_cost_ends_unattended_work(project):
    _envelope()
    script = script_good()
    script["steps"]["tests.test_author"][0]["cost"] = None
    for listing in script["steps"].values():
        for action in listing:
            action.setdefault("commands", ["python -m pytest -q"])
    schedule.night_run(["demo"], directory=Directory({"mock": Mock(script)}))
    line = schedule.night_run(["demo"], directory=_directory())[0]
    assert not line["runs"] and "not checkable" in line["messages"][0], line


def test_maximum_duration_ends_the_run_between_two_steps(project, monkeypatch):
    from datetime import timedelta
    from dirigent.common import now, set_clock
    begin = now()
    _envelope(max_duration_minutes=30)
    original = Mock.execute

    def slow(self, *arguments):
        result = original(self, *arguments)
        set_clock(now() + timedelta(minutes=20))
        return result

    monkeypatch.setattr(Mock, "execute", slow)
    set_clock(begin)
    try:
        schedule.night_run(["demo"], directory=_directory())
        waits = Project.load("demo").state()["packages"]["P-001"]["waits"]
        assert "maximum duration of the envelope (30 minutes)" in waits["text"] and _steps(project) == 2
    finally:
        set_clock(None)


def test_limits_must_be_numbers(project):
    for name, value in (("budget_total", None), ("budget_total", "10"), ("budget_day", -1),
                        ("budget_total", float("nan")), ("max_duration_minutes", None), ("budget_total", True)):
        _envelope(**{name: value})
        line = schedule.night_run(["demo"], directory=_directory())[0]
        assert line["result"] == "no envelope" and name in line["messages"][0], (name, value, line)
    _envelope(budget_day=None)
    assert schedule.night_run(["demo"], directory=_directory())[0]["runs"]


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
