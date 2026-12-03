"""DI-72: packages from GitHub issues, read through gh (replaced here)."""

from __future__ import annotations

import json

import pytest

from dirigent import cli, issues
from dirigent.common import DirigentError

ISSUES = [
    {"number": 12, "title": "Reject sum with text", "url": "https://github.com/o/r/issues/12",
     "labels": [{"name": "dirigent"}, {"name": "size:small"}, {"name": "risk:high"}],
     "body": "Background\n\n## Acceptance criteria\n- [ ] Text raises TypeError\n- Error case: empty input reports an error\n\n## Other\n- whatever"},
    {"number": 13, "title": "Without criteria", "url": "https://github.com/o/r/issues/13", "labels": [], "body": "only text"},
    {"number": 14, "title": "K-Lines", "url": "https://github.com/o/r/issues/14", "labels": [],
     "body": "K1: computes\nK2: error case reports"},
]


@pytest.fixture
def gh(monkeypatch):
    calls = []

    def fake(repo, label):
        calls.append((repo, label))
        return 0, json.dumps(ISSUES), ""

    monkeypatch.setattr(issues, "gh_issues", fake)
    return calls


def test_di72_k1_criteria_and_labels():
    line = issues.to_line(ISSUES[0])
    assert line["id"] == "GH-12" and line["size"] == "small" and line["risk"] == "high"
    assert line["criteria"] == ["Text raises TypeError", "Error case: empty input reports an error"]
    assert issues.criteria(ISSUES[2]["body"]) == ["computes", "error case reports"]
    assert issues.criteria("only text") == []


def test_di72_k2_packages_in_dirigent_and_intake_gate(project, machine, gh, capsys):
    assert cli.main(["issues", "demo", "--repo", "o/r"]) == 0
    assert gh == [("o/r", "dirigent")]
    output = capsys.readouterr().out
    assert "GH-13 Without criteria: intake gate" in output and "GH-12 Reject sum with text: ready to start" in output
    m = machine()
    ids = [p.id for p in m.packages()]
    assert "P-001" in ids and {"GH-12", "GH-13", "GH-14"} <= set(ids)
    assert any(e["kind"] == "issues_read" and e["count"] == 3 for e in m.events())
    package = next(p for p in m.packages() if p.id == "GH-12")
    text = m.pr_text(package)
    assert "Reference: issue https://github.com/o/r/issues/12" in text and "#12" not in text


def test_di72_k3_error_case_without_repo_and_gh_error(project, monkeypatch):
    with pytest.raises(DirigentError, match="No repository"):
        issues.fetch(project)
    monkeypatch.setattr(issues, "gh_issues", lambda repo, label: (1, "", "not logged in"))
    with pytest.raises(DirigentError, match="not logged in"):
        issues.fetch(project, "o/r")


def test_di72_k4_backlog_key_id_has_precedence(project, machine, monkeypatch):
    monkeypatch.setattr(issues, "gh_issues", lambda repo, label: (0, json.dumps([{**ISSUES[0], "number": 1}]), ""))
    issues.fetch(project, "o/r")
    from dirigent.backlog import Package
    assert [p.id for p in issues.packages(project, [])] == ["GH-1"]
    assert issues.packages(project, [Package(id="GH-1", story="already there", criteria=["x"])]) == []
