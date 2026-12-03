"""DI-69: analyze a run as a timeline from the journal."""

from __future__ import annotations

import json

import pytest

from dirigent import analysis, cli
from dirigent.common import DirigentError

from conftest import script_good


def test_di69_k1_timeline_with_way_back_cost_and_numbers(project, machine, capsys):
    book = script_good()
    wrong = {"files": {"calculator.py": "def summe(a, b):\n    return 0\n"}}
    book["steps"]["implementation.implementer"] = [wrong] + book["steps"]["implementation.implementer"]
    m = machine(book)
    m.run("P-001")
    a = analysis.analyze(m, "P-001")
    assert a["runs"] == 1 and a["rounds"] == 1 and a["waits"] == "acceptance_confirm"
    assert a["ways_back"] == {"evidence red: check_command": 1}
    total = sum(e["cost"]["amount"] for e in m.events() if e["kind"] == "step_finished")
    assert a["cost"]["USD"] == pytest.approx(total)
    texts = [z["text"] for z in a["lines"]]
    assert "evidence check_command: failed (exit code 1)" in texts
    assert "back to implementation after evidence: evidence red: check_command" in texts
    nos = [z["no"] for z in a["lines"]]
    assert nos == sorted(nos)
    output = analysis.text(a)
    assert "Ways back: evidence red: check_command (1×)." in output and "## Timeline" in output


def test_di69_k2_error_case_package_without_journal(project, machine):
    with pytest.raises(DirigentError, match="P-404"):
        analysis.analyze(machine(), "P-404")


def test_di69_cli_json(project, machine, capsys):
    machine().run("P-001")
    assert cli.main(["analyze", project.name, "P-001", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["package"] == "P-001" and data["lines"]

