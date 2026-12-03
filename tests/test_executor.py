"""Executor dispensable (DI-09), contract matrix (DI-15), actual executor recorded (DI-19)."""

import json

from conftest import script_good, machine_for

from dirigent import contract_matrix
from dirigent.executor import Mock, Directory
from dirigent.executor.agents import ClaudeCode, Codex
from dirigent.executor.contract import Executor, Assignment, CAPABILITIES
from dirigent.machine import Machine, Options
from dirigent.project import Project
from dirigent.preflight import verify as preflight


class Missing(Executor):
    name = "gone"

    def available(self):
        return False, "program gone, not found"


def _with_missing(project, project_dir, preflight_on=True):
    catalog = json.loads((project_dir / "catalog.json").read_text())
    for e in catalog["entries"]:
        e["executor"] = "gone"
    (project_dir / "catalog.json").write_text(json.dumps(catalog))
    directory = Directory({"gone": Missing()})
    return Machine(Project.load("demo"), directory=directory, options=Options(preflight=preflight_on))


def test_missing_executor_in_preflight_check(project, project_dir):
    m = _with_missing(project, project_dir)
    findings = preflight(m, m.packages()[0], check_command_execute=False)

    assert any(b["result"] == "obstacle" and "not available" in b["text"] for b in findings)
    result = m.run("P-001")
    assert result.result == "obstacle"


def test_missing_executor_ends_limited_never_passed(project, project_dir):
    m = _with_missing(project, project_dir, preflight_on=False)
    result = m.run("P-001")
    assert result.result == "limited"
    assert "no executor available" in result.text
    assert m.package_state("P-001")["state"] is None


def test_all_capabilities_explained():
    from dirigent.executor import FACTORIES

    for name, factory in FACTORIES.items():
        capable = factory().capabilities()
        assert set(CAPABILITIES) <= set(capable), name
        assert all(isinstance(reason, str) and reason for _, reason in capable.values()), name
    assert not Executor().can("write")  # what is not declared is locked


def test_divergent_model_is_not_evidenced(machine, project):
    d = script_good()
    d["steps"]["implementation.implementer"][0]["model"] = "whole-other-model"
    m = machine(d)
    m.run("P-001")
    ps = m.package_state("P-001")
    assert ps["waits"]["reason"] == "not_evidenced"
    assert ps["state"] == "done"  # the acceptance did not run
    notices = [e["text"] for e in project.journal.read() if e["kind"] == "notice"]
    assert any("whole-other-model" in h for h in notices)


def test_acceptance_reports_model_the_implementation(machine):
    d = script_good()
    d["steps"]["acceptance.reality-checker"][0]["model"] = "model-a"  # like the implementation
    m = machine(d)
    m.run("P-001")
    assert m.package_state("P-001")["waits"]["reason"] == "not_evidenced"


def test_claude_code_output_becomes_read(tmp_path):
    output = "\n".join(json.dumps(e) for e in [
        {"type": "system", "subtype": "init", "model": "claude-sonnet-5-5", "claude_code_version": "2.0.0", "session_id": "s"},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "pytest -q"}}]}},
        {"type": "result", "subtype": "success", "is_error": False, "result": "ok", "total_cost_usd": 0.42,
         "usage": {"input_tokens": 100, "output_tokens": 20, "cache_read_input_tokens": 5}},
    ])
    assignment = Assignment(step="s", project="p", package="P", stage="x", role="r", text="", workdir=tmp_path,
                      note_path=tmp_path / "n.md", write_area=[], tier="standard", model="claude-sonnet-5-5")
    e = ClaudeCode().analyze(assignment, output)
    assert e.status == "ok" and e.cost == {"amount": 0.42, "unit": "USD"}
    assert e.reported["model"] == "claude-sonnet-5-5" and e.commands == ["pytest -q"]
    assert e.quantities == {"input": 105, "output": 20, "cache_read": 5, "cache_write": 0}
    command, input_ = ClaudeCode().command(assignment)
    assert "Edit,Bash" in command and input_ == ""  # read-only: Edit and Bash locked


def test_claude_code_without_global_setup(tmp_path):
    """DI-42: global plugins, hooks, MCP servers and CLAUDE.md do not flow into a stage."""
    for area in (["**"], []):
        assignment = Assignment(step="s", project="p", package="P", stage="x", role="r", text="", workdir=tmp_path,
                          note_path=tmp_path / "n.md", write_area=area, tier="standard")
        command, _ = ClaudeCode().command(assignment)
        assert command[command.index("--setting-sources") + 1] == "project"
        assert "--strict-mcp-config" in command and "--mcp-config" not in command


def test_codex_cost_only_as_projection(tmp_path):
    output = json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1000, "output_tokens": 1000}})
    assignment = Assignment(step="s", project="p", package="P", stage="x", role="r", text="", workdir=tmp_path,
                      note_path=tmp_path / "n.md", write_area=["**"], tier="standard",
                      prices={"input": 1, "output": 2, "per": 1000, "unit": "USD"})
    e = Codex().analyze(assignment, output)
    assert e.cost is None and e.quantities == {"input": 1000, "output": 1000}
    from dirigent.executor.contract import cost_from_quantities
    assert cost_from_quantities(e.quantities, assignment.prices) == {"amount": 3.0, "unit": "USD", "estimated": True}


def test_contract_matrix_against_mocks():
    lines = contract_matrix.matrix(executor=["claude-code", "codex"])
    values = {(z["executor"], z["assurance"]): z["result"] for z in lines}
    assert all(z["result"] in contract_matrix.RESULTS for z in lines)
    assert values[("claude-code", "writes_in_workdir")] == "passed"
    assert values[("claude-code", "can_be_halted")] == "passed"
    assert values[("codex", "reports_model")] == "skipped"
    assert not any(z["result"] == "failed" for z in lines)


def test_contract_matrix_live_without_commitment_is_blocked(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(contract_matrix.mocks_folder(tmp_path / "bin")) + ":" + __import__("os").environ["PATH"])
    lines = contract_matrix.matrix(live=True, executor=["opencode"])
    assert lines[0]["result"] == "blocked"


def test_cache_shares_separated_and_cheaper_computed(tmp_path):
    """DI-43: cached input is kept separate and costs the cache price if the catalog names one."""
    from dirigent.executor.contract import cost_from_quantities

    output = json.dumps({"type": "turn.completed",
                          "usage": {"input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 100}})
    assignment = Assignment(step="s", project="p", package="P", stage="x", role="r", text="", workdir=tmp_path,
                      note_path=tmp_path / "n.md", write_area=[], tier="standard")
    e = Codex().analyze(assignment, output)
    assert e.quantities == {"input": 1000, "output": 100, "cache_read": 800}
    without = cost_from_quantities(e.quantities, {"input": 1, "output": 2, "per": 1000})
    with_ = cost_from_quantities(e.quantities, {"input": 1, "output": 2, "cache_read": 0.1, "per": 1000})
    assert without["amount"] == 1.2  # counter check: without a cache price everything counts as input
    assert with_["amount"] == round((200 * 1 + 800 * 0.1 + 100 * 2) / 1000, 6)


def test_daily_report_names_cache_share():
    from dirigent.report import token_line

    line = token_line([{"quantities": {"input": 1000, "output": 50, "cache_read": 750, "cache_write": 0}},
                         {"quantities": {"input": 200, "output": 10}}])
    assert "1,200 input" in line and "75% of the input read from the cache" in line
    assert token_line([{"quantities": None}]) == ""
