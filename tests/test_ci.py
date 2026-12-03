"""DI-67: state of the CI on the pull request until the merge; the merge stays with the human."""

from __future__ import annotations

import json

from dirigent import ci
from dirigent.report import status_lines


def _until_merge(m):
    assert m.run("P-001").result == "waits"
    assert m.approve("P-001") == "accepted"
    m.e("pull_request", package="P-001", url="https://example.org/pr/1", draft=True)


def _gh(monkeypatch, answers):
    calls = []

    def fake(folder, branch):
        calls.append(branch)
        return answers.pop(0) if len(answers) > 1 else answers[0]

    monkeypatch.setattr(ci, "gh_checks", fake)
    return calls


def test_di67_k1_green_ci_stands_in_halt_and_in_status(project, machine, monkeypatch):
    m = machine()
    _until_merge(m)
    calls = _gh(monkeypatch, [(0, json.dumps([{"name": "verify", "bucket": "pass"}]))])
    result = m.run("P-001")
    assert result.result == "waits" and "CI green" in result.text
    assert calls == ["dirigent/P-001"]
    assert m.package_state("P-001")["ci"]["result"] == "passed"
    assert "CI green" in "\n".join(status_lines(m))
    # without a change no new event
    m.observe()
    assert len([e for e in m.events() if e["kind"] == "ci_snapshot"]) == 1


def test_di67_k2_error_case_red_ci_becomes_reported_and_not_merged(project, machine, monkeypatch):
    m = machine()
    _until_merge(m)
    _gh(monkeypatch, [(8, json.dumps([{"name": "verify", "bucket": "pending"}])),
                      (1, json.dumps([{"name": "verify", "bucket": "fail"}, {"name": "lint", "bucket": "pass"}]))])
    assert "CI still running: verify" in m.run("P-001").text
    messages = m.observe()
    assert messages == ["P-001: CI red: verify"]
    ps = m.package_state("P-001")
    assert ps["ci"]["red"] == ["verify"] and not ps["merged"] and ps["waits"]["reason"] == "merge"
    assert m.observe() == []  # reporting once is enough


def test_di67_without_gh_and_without_checks():
    assert ci.analyze([]) == {"result": "none", "red": [], "open": []}
    assert ci.analyze([{"name": "a", "bucket": "cancel"}])["result"] == "failed"
    assert ci.analyze([{"name": "a", "bucket": "skipping"}])["result"] == "passed"


def test_di67_read_without_json(monkeypatch, tmp_path):
    for answer, expected in [((1, "no checks reported on the 'x' branch"), "none"),
                              ((-1, ""), "not_checked"), ((4, "HTTP 401"), "not_checked")]:
        monkeypatch.setattr(ci, "gh_checks", lambda folder, branch, a=answer: a)
        assert ci.read(tmp_path, "x")["result"] == expected
