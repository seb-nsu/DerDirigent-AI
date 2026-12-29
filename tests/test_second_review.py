"""DI-63: second review by another model family; DI-64: further optional specialist roles; DI-83: blind."""

from __future__ import annotations

import json

import pytest

from dirigent.playbook import Playbook
from dirigent.common import DirigentError

from conftest import CATALOG, script_good, git


def _configure(folder, catalog=None, **values):
    file = folder / "dirigent.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    data.update(values)
    file.write_text(json.dumps(data), encoding="utf-8")
    if catalog is not None:
        (folder / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "Settings")


def _catalog_with_second_family():
    catalog = json.loads(json.dumps(CATALOG))
    catalog["entries"].append({"name": "z-standard", "tier": "standard", "executor": "mock", "model": "foreign-1",
                                 "provider": "second", "prices": {"input": 1, "output": 1, "per": 1000, "unit": "USD"},
                                 "projects": ["*"], "private_allowed": True, "comparison": "test"})
    return catalog


def _script():
    book = script_good()
    book["steps"]["second_review.second_reviewer"] = [{"verdict": "passed", "findings": []}]
    return book


def test_di63_second_review_is_off_until_enabled(project, machine):
    m = machine()
    assert not m.active(m.packages()[0], next(s for s in m.flow.stages if s.name == "second_review"))


def test_di63_k1_second_reviewer_comes_off_other_family(project, project_dir, machine):
    _configure(project_dir, catalog=_catalog_with_second_family(), roles={"second_reviewer": True})
    m = machine(_script())
    plan = {z["stage"]: z for z in m.plan(m.packages()[0]) if z.get("role")}
    assert plan["implementation"]["model"].startswith("model-a")
    assert plan["second_review"]["model"] == "foreign-1"
    result = m.run("P-001")
    assert result.result == "waits", result
    step = [e for e in m.events() if e["kind"] == "step_finished" and e.get("stage") == "second_review"]
    assert step and step[0]["status"] == "ok"
    assert m.family("model-a") == {"model-a", "model-a-small", "model-a-large", "model-b"}


def test_di63_k2_error_case_without_other_family_obstacle_in_preflight_check(project, project_dir, machine):
    _configure(project_dir, roles={"second_reviewer": True})
    result = machine(_script(), preflight=True).run("P-001")
    assert result.result == "obstacle" and "second_review/second_reviewer" in result.text


def test_di63_unknown_stage_in_other_family_as(tmp_path):
    folder = tmp_path / "mini"
    (folder / "roles").mkdir(parents=True)
    (folder / "roles" / "a.md").write_text("# A\n", encoding="utf-8")
    (folder / "package.json").write_text(json.dumps({
        "name": "mini", "stages": [{"name": "x", "type": "execution", "roles": ["a"], "other_family_as": "doesnotexist"}],
        "roles": {"a": {"text": "roles/a.md"}}}), encoding="utf-8")
    with pytest.raises(DirigentError, match="other_family_as"):
        Playbook.load(folder)


@pytest.mark.parametrize("role", ["frontend", "performance", "operations", "devops", "database", "incident", "data", "payments"])
def test_di64_new_specialist_roles_are_optional_with_own_core(project, machine, role):
    flow = machine().flow
    spec = flow.roles[role]
    assert spec["optional"] is True
    text = flow.role_text(role)
    assert "`cause`" in text and "Perspective" in text
    review = next(s for s in flow.stages if s.name == "review")
    assert role not in flow.roles_for(review, "full")


# DI-83 ------------------------------------------------------------------------------------

SECRET = "FIRST-VERDICT-7731"


def _first_review_with_verdict():
    book = _script()
    book["steps"]["review"] = [{"verdict": "passed", "note": f"I think: {SECRET}", "findings": [
        {"kind": "risk", "severity": "important", "blocked": False, "case": f"{SECRET} case", "location": "calculator.py:1",
         "proposal": f"{SECRET} proposal"}]}]
    return book


def _spy(monkeypatch, action=None):
    """What a step could read: its assignment, its files and everything in the work folder."""
    from dirigent.executor.mock import Mock

    seen = {}
    original = Mock.execute

    def execute(self, assignment, book=None):
        readable = assignment.text + json.dumps(assignment.files)
        for path in assignment.workdir.rglob("*"):
            if path.is_file():
                readable += path.read_text(encoding="utf-8", errors="replace")
        seen[assignment.stage] = readable
        if action:
            action(assignment)
        return original(self, assignment, book)

    monkeypatch.setattr(Mock, "execute", execute)
    return seen


def test_di83_k1_second_reviewer_sees_no_trace_of_the_first_verdict(project, project_dir, machine, monkeypatch):
    _configure(project_dir, catalog=_catalog_with_second_family(), roles={"second_reviewer": True})
    seen = _spy(monkeypatch)
    m = machine(_first_review_with_verdict())
    assert m.run("P-001").result == "waits"
    assert SECRET not in seen["second_review"] and "## Independent check" in seen["second_review"]
    # counter check: the acceptance after it still gets findings and notes
    assert SECRET in seen["acceptance"]
    notes = m.workdir("P-001") / ".dirigent-notes"
    assert any(SECRET in p.read_text(encoding="utf-8") for p in notes.glob("*review*"))
    assert any("second_review" in p.name for p in notes.iterdir())
    assert not m._notes_store("P-001").exists()


def test_di83_k2_error_case_crash_loses_no_notes(project, project_dir, machine, monkeypatch):
    _configure(project_dir, catalog=_catalog_with_second_family(), roles={"second_reviewer": True})
    m = machine(_first_review_with_verdict())
    folder = m.workdir_secure("P-001")
    notes = folder / ".dirigent-notes"
    notes.mkdir()
    (notes / "old.md").write_text("old", encoding="utf-8")
    (notes / "both.md").write_text("first", encoding="utf-8")
    # A killed process never reaches the end of the stage.
    killed = m._notes_hidden("P-001", folder)
    killed.__enter__()
    assert not notes.exists()
    notes.mkdir()
    (notes / "both.md").write_text("newer", encoding="utf-8")
    del m
    m = machine()
    m.workdir_secure("P-001")
    assert {p.name: p.read_text(encoding="utf-8") for p in notes.iterdir()} == {"old.md": "old", "both.md": "newer"}
    assert killed


def test_di83_error_case_independent_only_on_verdicts(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({
        "name": "mini", "stages": [{"name": "x", "type": "human", "independent": True}]}), encoding="utf-8")
    with pytest.raises(DirigentError, match="independent needs"):
        Playbook.load(tmp_path)
