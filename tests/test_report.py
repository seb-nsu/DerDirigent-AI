"""Board (DI-01), visible holds (DI-02), forecast (DI-04), cost comparison (DI-08), metrics."""

import re
from datetime import datetime, timedelta, timezone

from conftest import script_good

from dirigent import board, common
from dirigent.report import metrics, forecast, status_lines, daily_report, comparison_single_tier, proposals
from dirigent.catalog import Catalog


def test_board_has_exact_three_blocks_and_shows_missing(machine):
    m = machine()
    text = board.generate([m])
    assert re.findall(r"<h2>(.*?)</h2>", text) == [
        "What is next?", "What is being worked on right now?", "Is the state on plan?"]
    assert "missing" in text  # no run yet: rework and costs are missing, not 0
    assert "Costs overall: 0" not in text
    m.run("P-001")
    text = board.generate([m])
    assert "waits for you: confirm acceptance" in text
    assert "Costs overall: 0.05 USD" in text or "Costs overall: 0.04 USD" in text


def test_status_waiting_top_with_reason_and_age(machine):
    m = machine()
    m.run("P-001")
    lines = status_lines(m)
    assert lines[1].startswith("  ! P-001: waits for you: confirm acceptance")
    assert "since" in lines[1] and "needs: dirigent approve" in lines[1]


def test_blocked_has_reason_and_needs(machine):
    d = script_good()
    d["steps"]["acceptance.reality-checker"] = [{"verdict": "criterion_unclear"}]
    m = machine(d)
    m.run("P-001")
    text = "\n".join(status_lines(m))
    assert "waits for you: criterion wrong or unclear" in text


def test_daily_report_sets_numerics_off_the_code(machine):
    m = machine()
    m.run("P-001")
    text = daily_report(m)
    for section in ("States reached", "Rejected", "Waiting for you", "Not tested", "Costs", "Scope", "Forecast", "Chosen tiers"):
        assert f"## {section}" in text
    assert "P-001: done" in text
    assert "too little data for a forecast" in text
    assert "The comparison says nothing about the quality" in text or "not computable" in text


def test_not_tested_stands_verbatim_there(machine):
    d = script_good()
    d["steps"]["tests.test_author"][0]["cost"] = None  # holds before the evidence gate
    m = machine(d)
    m.run("P-001")
    assert "P-001: not tested" in daily_report(m)


def test_forecast_from_minimum_count():
    common.set_clock(datetime(2026, 11, 25, tzinfo=timezone.utc))
    events = []
    for i in range(6):
        time = (datetime(2026, 11, 25, tzinfo=timezone.utc) - timedelta(days=3 * i + 1)).isoformat().replace("+00:00", "Z")
        events.append({"kind": "state", "package": f"P-{i}", "state": "done", "time": time})
    assert "too little data" in forecast(events, 4, minimum_count=10)
    text = forecast(events, 4, minimum_count=5)
    assert "done between" in text and "throughput" in text


def test_comparison_with_one_tier(machine, project):
    d = script_good()
    for listing in d["steps"].values():
        for action in listing:
            action["quantities"] = {"input": 1000, "output": 100}
    m = machine(d)
    m.run("P-001")
    texts = comparison_single_tier(m.events(), m.catalog)
    assert any("throughout would be" in t and "strong" in t and "quality" in t and "2026-11-01" in t for t in texts)
    without = comparison_single_tier([], m.catalog)
    assert "not computable" in without[0]


def test_metrics_and_proposals():
    lines = [
        {"stage": "review", "tier": "cheap", "size": "small", "packages": 12, "rounds_per_package": 0.2, "first_time": 0.9, "cost_per_accepted": 0.1},
        {"stage": "review", "tier": "standard", "size": "small", "packages": 11, "rounds_per_package": 0.2, "first_time": 0.9, "cost_per_accepted": 0.3},
        {"stage": "review", "tier": "strong", "size": "small", "packages": 3, "rounds_per_package": 0.1, "first_time": 1.0, "cost_per_accepted": 1.0},
    ]
    texts = proposals(lines, minimum_count=10)
    assert len(texts) == 1 and "cheap" in texts[0] and "33%" in texts[0]
    assert proposals(lines, minimum_count=20) == []


def test_metrics_off_the_journal(machine):
    m = machine()
    m.run("P-001")
    m.approve("P-001")
    lines = metrics(m.events())
    implementation = [z for z in lines if z["stage"] == "implementation"][0]
    assert implementation["packages"] == 1 and implementation["first_time"] == 1.0 and implementation["size"] == "small"


def test_di27_causes_and_deviation_in_findings_reach_the_daily_report(machine):
    findings = [{"kind": "deviation" if n else "error", "severity": "minor", "blocked": False, "case": f"case {n}",
                 "location": "calculator.py:1", "proposal": f"proposal {n}", "cause": "context"} for n in range(3)]
    findings.append({"kind": "error", "severity": "minor", "blocked": False, "case": "case x", "proposal": "x", "cause": "guessed"})
    script = script_good()
    script["steps"]["review.guardrails"] = [{"verdict": "passed", "findings": findings}]
    m = machine(script)
    m.run("P-001")
    kinds = [f["kind"] for f in m.package_state("P-001")["findings"].values()]
    assert kinds.count("deviation") == 2 and kinds.count("error") == 2
    text = daily_report(m)
    assert "context missing: 3, verdict was wrong: 0, without cause: 1" in text  # an unknown cause counts as none
    assert "mostly the assignments lacked something" in text
