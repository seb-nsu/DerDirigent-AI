"""DI-65: extra checks such as a backlog check or an accessibility test as evidence in the evidence gate."""

from __future__ import annotations

import json
import sys

import pytest

from dirigent.executor.mock import Mock

from conftest import git


@pytest.fixture
def assignments(monkeypatch):
    listing = []
    original = Mock.execute

    def record(self, assignment, book=None):
        listing.append((assignment.stage, assignment.role, assignment.text))
        return original(self, assignment, book)

    monkeypatch.setattr(Mock, "execute", record)
    return listing


def _configure(folder, checks):
    (folder / "red.py").write_text("import sys\nprint('3 Verstöße gegen WCAG 1.4.3')\nsys.exit(1)\n", encoding="utf-8")
    (folder / "green.py").write_text("print('Backlog in Ordnung')\n", encoding="utf-8")
    file = folder / "dirigent.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    data["extra_checks"] = checks
    file.write_text(json.dumps(data), encoding="utf-8")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "Zusatzprüfungen")


def _extra(m):
    return {e["name"]: e for e in m.events() if e["kind"] == "evidence" and e.get("evidence_kind") == "extra"}


def test_di65_k1_evidence_items_and_notice_on_the_reviewer(project, project_dir, machine, assignments):
    _configure(project_dir, [
        {"name": "backlog-check", "command": [sys.executable, "green.py"]},
        {"name": "a11y", "command": [sys.executable, "red.py"]},
        {"name": "missing", "command": ["dirigent-does-not-exist-xyz", "--run"]},
    ])
    m = machine()
    assert m.run("P-001").result == "waits"
    evidence_items = _extra(m)
    assert evidence_items["backlog-check"]["result"] == "passed"
    assert evidence_items["a11y"]["result"] == "failed" and evidence_items["a11y"]["file"].endswith("-extra-a11y.txt")
    assert evidence_items["missing"]["result"] == "not_checked"
    review = [t for s, _, t in assignments if s == "review"][0]
    assert "## Extra checks" in review and "WCAG 1.4.3" in review and "missing: not_checked" in review
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"


def test_di65_k2_error_case_blocking_check_sends_back(project, project_dir, machine):
    _configure(project_dir, [{"name": "a11y", "command": [sys.executable, "red.py"], "blocked": True}])
    m = machine()
    m.run("P-001")
    after = [e for e in m.events() if e["kind"] == "rework"]
    assert after and "extra check a11y red" in after[0]["text"] and "WCAG 1.4.3" in after[0]["text"]
