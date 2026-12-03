"""Budget in Stufen, Hochrechnung, Schleifenbremse, Reservierung (DI-07, DI-18)."""

from datetime import datetime, timezone

from conftest import CODE, script_good

from dirigent import common
from dirigent.budget import Budget, amount_read
from dirigent.project import Project, register


def _step(no, step, run, stage, amount, unit="USD"):
    cost = None if amount is None else {"amount": amount, "unit": unit}
    return {"kind": "step_finished", "no": no, "step": step, "run": run, "stage": stage,
            "cost": cost, "time": "2026-11-20T10:00:00Z"}


def test_invalid_budget_applies_as_no_budget():
    assert amount_read("abc")[0] is None and "invalid budget" in amount_read("abc")[1]
    assert amount_read(0)[0] is None and amount_read(-3)[0] is None
    b = Budget({"run": "ten"}, [])
    assert b.run_amount is None and b.messages


def test_tiers_once_and_double_count():
    events = [_step(1, "s1", "L", "implementation", 2.6), _step(2, "s1", "L", "implementation", 2.6),
                  _step(3, "s2", "L", "implementation", 1.3)]
    b = Budget({"run": 5}, events)
    assert b.snapshot("L").total == 3.9  # s1 counts once
    assert b.new_tiers("L") == [50, 75]
    events.append({"kind": "budget_message", "run": "L", "tier": 50, "time": "x"})
    assert Budget({"run": 5}, events).new_tiers("L") == [75]


def test_unknown_cost_and_foreign_unit():
    b = Budget({"run": 5}, [_step(1, "s1", "L", "review", None), _step(2, "s2", "L", "review", 3, "token:x")])
    snapshot = b.snapshot("L")
    assert snapshot.unknown == 1 and snapshot.foreign == {"token:x": 3.0} and snapshot.total == 0
    may, reason = b.may_start("L", 0.1)
    assert not may and "not checkable" in reason


def test_reservation_limited_parallel_steps(tmp_path):
    b = Budget({"run": 1}, [], tmp_path / "res.json")
    assert b.may_start("L", 0.6)[0]
    b.reserve("s1", 0.6)
    may, reason = b.may_start("L", 0.6)
    assert not may and "remaining budget" in reason
    b.approve("s1")
    assert b.may_start("L", 0.6)[0]


def test_reservation_expires(tmp_path):
    b = Budget({"run": 1}, [], tmp_path / "res.json")
    b.reserve("s1", 0.9, seconds=-1)
    assert b.reservations() == {}


def test_loop_brake():
    events = [_step(i, f"s{i}", "L", "review", 0.1) for i in range(4)] + [_step(9, "s9", "L", "review", 1.0)]
    b = Budget({}, events)
    assert b.loop_brake("review", 1.0, 5)
    assert not b.loop_brake("review", 0.2, 5)
    assert not Budget({}, events[:2]).loop_brake("review", 9, 5)  # too few values


def test_month_forecast_names_period_and_assumption():
    common.set_clock(datetime(2026, 11, 21, 12, tzinfo=timezone.utc))
    events = [_step(1, "s1", "L", "review", 7.0)]
    text = Budget({"month": 100}, events).month_forecast(days=7)
    assert "last 7 days" in text and "assumption: same rate" in text
    assert "no monthly budget" in Budget({}, []).month_forecast()


def test_run_holds_at_100_percent(machine, project, project_dir):
    register("demo", project_dir, {"run": 0.05, "unit": "USD"})
    d = script_good()
    d["cost"] = 0.02
    m = machine(d)
    result = m.run("P-001")
    ps = m.package_state("P-001")
    assert ps["waits"]["reason"] == "budget"
    messages = [e["tier"] for e in project.journal.read() if e["kind"] == "budget_message"]
    assert messages == [50, 75, 90, 100]  # every tier once
    assert result.result == "waits"


def test_unknown_cost_stop_new_paid_steps(machine, project):
    d = script_good()
    d["steps"]["tests.test_author"][0]["cost"] = None
    m = machine(d)
    m.run("P-001")
    ps = m.package_state("P-001")
    assert ps["waits"]["reason"] == "budget"
    assert "not checkable" in ps["waits"]["text"]
    estimate = [e for e in project.journal.read() if e["kind"] == "estimate"]
    assert estimate  # estimate before the start of the team
