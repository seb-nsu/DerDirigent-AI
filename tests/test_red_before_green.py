"""DI-70: new tests must be red without the implementation (red before green)."""

from __future__ import annotations

import json

from conftest import TEST_CODE, script_good, git

ALWAYS_GREEN = "def test_k1_summe():\n    assert True\n\n\ndef test_fehlerfall_text():\n    assert 1 == 1\n"


def _evidence_items(m):
    return [e for e in m.events() if e["kind"] == "evidence" and e.get("evidence_kind") == "red_before_green"]


def test_di70_k1_real_tests_are_previously_red(project, machine):
    m = machine()
    assert m.run("P-001").result == "waits"
    assert [b["result"] for b in _evidence_items(m)] == ["passed"]
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"


def test_di70_k2_error_case_always_green_tests_go_back_on_the_tests(project, machine):
    book = script_good()
    book["steps"]["tests.test_author"] = [{"files": {"tests/test_calculator.py": ALWAYS_GREEN}},
                                           {"files": {"tests/test_calculator.py": TEST_CODE}}]
    m = machine(book)
    result = m.run("P-001")
    assert result.result == "waits", result
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"
    after = [e for e in m.events() if e["kind"] == "rework"]
    assert len(after) == 1 and after[0]["target"] == "tests" and "already green without the implementation" in after[0]["text"]
    assert [b["result"] for b in _evidence_items(m)] == ["failed", "passed"]


def test_di70_switchable(project, project_dir, machine):
    file = project_dir / "dirigent.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    data["red_before_green"] = False
    file.write_text(json.dumps(data), encoding="utf-8")
    git(project_dir, "commit", "-qam", "off")
    book = script_good()
    book["steps"]["tests.test_author"] = [{"files": {"tests/test_calculator.py": ALWAYS_GREEN}}]
    m = machine(book)
    assert m.run("P-001").result == "waits"
    assert not _evidence_items(m)
