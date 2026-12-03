"""Fewer tokens in judging stages (DI-44 to DI-47), each with a counter check."""

from __future__ import annotations

import pytest

from dirigent import machine_assignment as machine_module
from dirigent.executor.mock import Mock

from conftest import CODE, script_good

FINDING = {"kind": "error", "severity": "critical", "blocked": True, "case": "summe(1e308, 1e308) ergibt inf",
          "location": "calculator.py:4", "proposal": "Überlauf prüfen"}


@pytest.fixture
def assignments(monkeypatch):
    """Records every assignment (stage, role, text)."""
    listing: list[tuple[str, str, str]] = []
    original = Mock.execute

    def record(self, assignment, book=None):
        listing.append((assignment.stage, assignment.role, assignment.text))
        return original(self, assignment, book)

    monkeypatch.setattr(Mock, "execute", record)
    return listing


@pytest.fixture
def as_agent(monkeypatch):
    """The mock counts as an agent program with a read tool."""
    monkeypatch.setattr(machine_module, "AGENTS_PROGRAMS", {"mock"})


def _texts(assignments, stage, role=None):
    return [t for s, r, t in assignments if s == stage and (role is None or r == role)]


def _with_rework():
    d = script_good()
    d["steps"]["implementation.implementer"] = [
        {"files": {"calculator.py": CODE}},
        {"files": {"calculator.py": CODE + "\n# Überlauf geprüft\n"}},
    ]
    d["steps"]["review.guardrails"] = [{"verdict": "failed", "findings": [FINDING]},
                                           {"verdict": "passed", "findings": []}]
    return d


# DI-44 -------------------------------------------------------------------------


def test_green_evidence_only_with_the_end_the_test_output(machine, assignments, monkeypatch):
    monkeypatch.setattr(machine_module, "EVIDENCE_GREEN_CHARS", 40)
    machine().run("P-001")
    acceptance = _texts(assignments, "acceptance")[0]
    assert "Result passed" in acceptance and "[shortened: the first" in acceptance


def test_counter_check_short_test_output_stays_whole(machine, assignments):
    machine().run("P-001")
    assert "[shortened" not in _texts(assignments, "acceptance")[0]


# DI-45 -------------------------------------------------------------------------


def test_recheck_sees_only_the_correction(machine, assignments, as_agent):
    machine(_with_rework()).run("P-001")
    first, second = _texts(assignments, "review", "guardrails")
    assert "## Correction since" not in first and "## Diff of the package\n<<<DATA" in first
    assert "## Correction since your last check" in second
    assert "+# Überlauf geprüft" in second
    assert "## Your open findings" in second and "summe(1e308" in second
    # The whole diff is only available as a file, not embedded.
    assert "package-diff.patch" in second and "<<<DATA id" in second
    assert "def summe" not in second.split("## Correction since")[0]
    # The acceptance still sees the whole diff.
    assert "## Diff of the package\n<<<DATA" in _texts(assignments, "acceptance")[0]


def test_counter_check_without_agents_program_stays_the_whole_diff(machine, assignments):
    machine(_with_rework()).run("P-001")
    second = _texts(assignments, "review", "guardrails")[1]
    assert "## Correction since" not in second and "## Diff of the package\n<<<DATA" in second


# DI-46 -------------------------------------------------------------------------


def test_large_diff_as_file(machine, assignments, as_agent, monkeypatch):
    monkeypatch.setattr(machine_module, "DIFF_EMBED", 10)
    m = machine()
    m.run("P-001")
    review = _texts(assignments, "review")[0]
    assert ".dirigent-notes/package-diff.patch" in review and "calculator.py" in review
    assert "## Diff of the package\n<<<DATA" not in review
    file = m.workdir("P-001") / ".dirigent-notes" / "package-diff.patch"
    assert "def summe" in file.read_text(encoding="utf-8")


def test_counter_check_smaller_diff_stays_embedded(machine, assignments, as_agent):
    machine().run("P-001")
    assert "## Diff of the package\n<<<DATA" in _texts(assignments, "review")[0]


# DI-47 -------------------------------------------------------------------------


def test_role_dropped_only_if_all_paths_fit(machine):
    flow = machine().flow
    assert flow.role_dropped("security", ["README.md", "docs/a.md"])
    assert not flow.role_dropped("security", ["README.md", "calculator.py"])
    assert not flow.role_dropped("security", [])
    assert not flow.role_dropped("guardrails", ["README.md"])


def test_without_subject_stays_at_least_a_role(machine, project, assignments):
    m = machine()
    for role in ("guardrails", "security"):
        m.flow.roles[role]["dropped_if_only"] = ["**"]
    m.run("P-001")
    assert [r for s, r, _ in assignments if s == "review"] == ["guardrails"]
    skipped = [e for e in project.journal.read() if e["kind"] == "role_skipped"]
    assert [e["role"] for e in skipped] == ["security"]


def test_counter_check_code_change_checks_all_roles(machine, assignments):
    machine().run("P-001")
    assert [r for s, r, _ in assignments if s == "review"] == ["guardrails", "security"]
