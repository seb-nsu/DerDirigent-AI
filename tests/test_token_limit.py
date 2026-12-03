"""DI-74: limits for tokens per run and per package, in addition to money."""

from __future__ import annotations

import json

from conftest import script_good, git


def _configure(folder, limits):
    file = folder / "dirigent.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    data["limits"] = limits
    file.write_text(json.dumps(data), encoding="utf-8")
    git(folder, "commit", "-qam", "Limits")


def _book():
    book = script_good()
    for keys, listing in book["steps"].items():
        book["steps"][keys] = [{**a, "quantities": {"input": 400, "output": 100}} for a in listing]
    return book


def test_di74_k1_without_limit_running_through(project, machine):
    assert machine(_book()).run("P-001").result == "waits"


def test_di74_k2_error_case_token_limit_holds_on(project, project_dir, machine):
    _configure(project_dir, {"tokens_per_run": 1000})
    m = machine(_book())
    result = m.run("P-001")
    ps = m.package_state("P-001")
    assert ps["waits"]["reason"] == "budget" and "token limit of the run reached: 1000 of 1000" in ps["waits"]["text"]
    assert len([e for e in m.events() if e["kind"] == "step_finished"]) == 2
    assert result.result == "waits"
