"""Evidence gate, diff check, locked paths, rounds and escalation (DI-13, DI-16)."""

import json
import sys

from conftest import CODE, TEST_CODE, script_good, git

from dirigent.common import json_read


def _with(script, keys, actions):
    script["steps"][keys] = actions
    return script


def test_executor_changes_state_file_becomes_discarded(machine, project):
    """DI-13: a changed state file leads to a discarded step and a hold."""
    d = _with(script_good(), "implementation.implementer", [{"files": {"calculator.py": CODE, "docs/flow/state.json": '{"pakete": {"P-001": {"zustand": "abgenommen"}}}'}}])
    m = machine(d)
    result = m.run("P-001")
    assert result.result == "waits"
    ps = m.package_state("P-001")
    assert ps["waits"]["reason"] == "discarded"
    assert ps["state"] != "done" and ps["state"] != "accepted"
    assert "docs/flow/state.json" in ps["waits"]["text"]
    # working folder reset, nothing committed
    assert not (m.workdir("P-001") / "docs/flow/state.json").exists()
    assert "accepted" not in (project.state_file.read_text())
    assert not (m.workdir("P-001") / "calculator.py").exists()


def test_project_file_is_locked(machine):
    d = _with(script_good(), "implementation.implementer", [{"files": {"calculator.py": CODE, "dirigent.json": "{}"}}])
    m = machine(d)
    m.run("P-001")
    assert m.package_state("P-001")["waits"]["reason"] == "discarded"


def test_test_author_may_only_tests(machine):
    d = _with(script_good(), "tests.test_author", [{"files": {"tests/test_calculator.py": TEST_CODE, "calculator.py": CODE}}])
    m = machine(d)
    m.run("P-001")
    ps = m.package_state("P-001")
    assert ps["waits"]["reason"] == "discarded"
    assert "outside the write area: calculator.py" in ps["waits"]["text"]


def test_reading_role_may_nothing_change(machine):
    d = _with(script_good(), "review", [{"verdict": "passed", "findings": [], "files": {"calculator.py": "broken"}}])
    m = machine(d)
    m.run("P-001")
    assert m.package_state("P-001")["waits"]["reason"] == "discarded"


def test_implementer_changes_tests_marked_evidence(machine):
    """DI-16: tests changed -> evidence marked, not done until the approval."""
    d = _with(script_good(), "implementation.implementer", [{"files": {"calculator.py": CODE, "tests/test_calculator.py": "def test_k1():\n    assert True\n"}}])
    m = machine(d)
    m.run("P-001")
    ps = m.package_state("P-001")
    assert ps["waits"]["reason"] == "check_changed"
    assert ps["state"] != "done"
    m.approve("P-001")
    m.run("P-001")
    ps = m.package_state("P-001")
    assert ps["state"] == "done"
    assert ps["waits"]["reason"] == "acceptance_confirm"


def test_no_work_is_never_done_and_rounds_rise_on(machine, project):
    """A writing step without a diff ends as no work. After the second
    unsuccessful round the third runs one tier higher, then a hold."""
    d = _with(script_good(), "implementation.implementer", [{"note": "nichts gemacht"}])
    d["steps"]["tests.test_author"] = [{"files": {"tests/test_calculator.py": "def test_k1():\n    assert True\n"}}]
    m = machine(d)
    result = m.run("P-001")
    ps = m.package_state("P-001")
    assert result.result == "waits"
    assert ps["waits"]["reason"] == "three_rounds"
    assert ps["state"] != "done"
    assert ps["rounds_total"] == 3
    evidence_items = [e for e in project.journal.read() if e["kind"] == "evidence"]
    assert evidence_items and all(b["result"] == "passed" for b in evidence_items)  # check command green, still no work
    tiers = [e["tier"] for e in project.journal.read() if e["kind"] == "step_started" and e["stage"] == "implementation"]
    assert tiers == ["standard", "standard", "standard", "strong"]
    reasons = [e["tier_reason"] for e in project.journal.read() if e["kind"] == "step_started" and e["stage"] == "implementation"]
    assert "escalation after 2 unsuccessful rounds" in reasons[-1]


def test_escalation_takes_the_acceptance_not_the_only_model(machine, project, project_dir):
    """Limit of the tier choice: if the acceptance has only one model, the implementation stays at the allowed value."""
    catalog = json.loads((project_dir / "catalog.json").read_text())
    catalog["entries"] = [e for e in catalog["entries"] if e["name"] != "a-strong"]
    (project_dir / "catalog.json").write_text(json.dumps(catalog))
    d = _with(script_good(), "implementation.implementer", [{"note": "nichts gemacht"}])
    d["steps"]["tests.test_author"] = [{"files": {"tests/test_calculator.py": "def test_k1():\n    assert True\n"}}]
    m = machine(d)
    m.run("P-001")
    tiers = [e["tier"] for e in project.journal.read() if e["kind"] == "step_started" and e["stage"] == "implementation"]
    assert tiers == ["standard"] * 4
    assert m.package_state("P-001")["waits"]["reason"] == "three_rounds"


def test_red_check_command_goes_with_error_output_back(machine, project):
    wrong = CODE.replace("return a + b", "return a - b")
    d = _with(script_good(), "implementation.implementer", [{"files": {"calculator.py": wrong}}, {"files": {"calculator.py": CODE}}])
    m = machine(d)
    m.run("P-001")
    rework = [e for e in project.journal.read() if e["kind"] == "rework"]
    assert len(rework) == 1 and rework[0]["check"] == "evidence"
    assert "assert" in rework[0]["text"] or "check command red" in rework[0]["text"]
    assert m.package_state("P-001")["state"] == "done"


def test_check_command_comes_off_the_main_branch(machine, project, project_dir):
    """A manipulated check command in the main branch with || true is refused (preflight check)."""
    data = json.loads((project_dir / "dirigent.json").read_text())
    data["check_command"] = "pytest || true"
    (project_dir / "dirigent.json").write_text(json.dumps(data))
    git(project_dir, "commit", "-qam", "broken")
    m = machine()
    result = m.run("P-001")
    assert result.result == "obstacle"
    assert "special characters" in result.text
    assert "special characters" in (project.obstacles).read_text()


def test_dependency_and_intake_gate(machine):
    m = machine()
    assert m.run("P-002").result == "obstacle"  # waits for P-001
    assert "intake gate" in m.run("P-003").text
    assert m.pull().id == "P-001"


def test_criterion_unclear_goes_into_backlog(machine):
    d = _with(script_good(), "acceptance.reality-checker", [{"verdict": "criterion_unclear", "reasoning": {"K1": "not checkable"}}])
    m = machine(d)
    m.run("P-001")
    ps = m.package_state("P-001")
    assert ps["waits"]["reason"] == "backlog"
    assert ps["blocked"]["reason"] == "criterion wrong or unclear"
    assert m.approve("P-001") == "package starts again"
    assert m.package_state("P-001")["stage"] == "tests"


def test_verdict_outside_the_listing_is_no_yes(machine, project):
    d = _with(script_good(), "acceptance.reality-checker", [{"verdict": "fine as is"}])
    m = machine(d)
    m.run("P-001")
    ps = m.package_state("P-001")
    assert ps["waits"]["reason"] == "executor"
    assert ps["state"] == "done"  # never accepted
    error = [e for e in project.journal.read() if e["kind"] == "step_finished" and e.get("stage") == "acceptance"]
    # three attempts per catalog entry, then a replacement (second strong entry), then a hold
    assert len(error) == 6 and all("allowed list" in e["reason"] for e in error)


def test_blocking_finding_sends_only_finding_list_back(machine, project):
    finding = {"kind": "error", "severity": "critical", "blocked": True, "case": "summe(1e308, 1e308) ergibt inf", "location": "calculator.py:4", "proposal": "Überlauf prüfen"}
    d = script_good()
    d["steps"]["review.guardrails"] = [{"verdict": "failed", "findings": [finding]}, {"verdict": "passed", "findings": []}]
    d["steps"]["review.security"] = [{"verdict": "passed", "findings": [{"kind": "risk", "proposal": "ohne Fall"}]}]
    m = machine(d)
    m.run("P-001")
    events = project.journal.read()
    nb = [e for e in events if e["kind"] == "rework"]
    assert nb[0]["check"] == "review" and nb[0]["only_roles"] == ["guardrails"]
    assert "summe(1e308" in nb[0]["text"]
    assert any(e["kind"] == "open_question" for e in events)  # no case, no finding
    # second review round only for the role concerned
    review = [e["role"] for e in events if e["kind"] == "step_started" and e["stage"] == "review"]
    assert review == ["guardrails", "security", "guardrails"]
