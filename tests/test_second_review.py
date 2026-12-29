"""DI-63: second review by another model family; DI-64: further optional specialist roles; DI-83: blind; DI-84: only a strong model of another provider."""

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


def _catalog_with_second_family(tier="strong", **values):
    catalog = json.loads(json.dumps(CATALOG))
    catalog["entries"].append({"name": f"z-{tier}", "tier": tier, "executor": "mock", "model": "foreign-1",
                                 "provider": "second", "prices": {"input": 1, "output": 1, "per": 1000, "unit": "USD"},
                                 "projects": ["*"], "private_allowed": True, "comparison": "test", **values})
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


# DI-84 ------------------------------------------------------------------------------------


def _steps(m, stage="second_review"):
    return [e for e in m.events() if e["kind"] == "step_started" and e.get("stage") == stage]


@pytest.mark.parametrize("tier", ["cheap", "standard"])
def test_di84_k1_weak_foreign_model_is_not_admitted_and_warned_about(project, project_dir, machine, tier):
    _configure(project_dir, catalog=_catalog_with_second_family(tier), roles={"second_reviewer": True})
    m = machine(_script(), preflight=True)
    result = m.run("P-001")
    assert result.result == "waits" and _steps(m) == []
    waits = m.package_state("P-001")["waits"]
    assert waits["reason"] == "acceptance_confirm"
    assert f"second_review/second_reviewer did not run" in waits["text"] and f"z-{tier} ({tier})" in waits["text"]
    assert "Warning: second_review/second_reviewer did not run" in m.pr_text(m.packages()[0])
    from dirigent.preflight import verify

    findings = verify(m, m.packages()[0], check_command_execute=False)
    assert [f["result"] for f in findings if f["check"] == "second_review"] == ["warning"]


def test_di84_k2_strong_foreign_model_runs_without_a_warning(project, project_dir, machine):
    _configure(project_dir, catalog=_catalog_with_second_family(), roles={"second_reviewer": True})
    m = machine(_script())
    m.run("P-001")
    assert [e["model"] for e in _steps(m)] == ["foreign-1"] and _steps(m)[0]["tier"] == "strong"
    assert "did not run" not in m.package_state("P-001")["waits"]["text"]


@pytest.mark.parametrize("phase", [
    {"tier": "standard"}, {"model": "foreign-1"}, {"model": "foreign-1", "tier": "strong"}, {"executor": "mock", "tier": "strong"}])
def test_di84_k3_error_case_settings_cannot_lift_a_weak_model(project, project_dir, machine, phase):
    _configure(project_dir, catalog=_catalog_with_second_family("standard"), roles={"second_reviewer": True},
               phases={"second_review": phase})
    m = machine(_script())
    m.run("P-001")
    assert _steps(m) == [] and "did not run" in m.package_state("P-001")["waits"]["text"]


def test_di84_k3_error_case_unknown_provider_is_not_foreign(project, project_dir, machine):
    _configure(project_dir, catalog=_catalog_with_second_family(provider=None), roles={"second_reviewer": True})
    m = machine(_script())
    m.run("P-001")
    assert _steps(m) == []


def test_di84_k4_long_reported_name_keeps_its_provider(project, project_dir, machine):
    _configure(project_dir, catalog=_catalog_with_second_family(), roles={"second_reviewer": True})
    book = _script()
    book["steps"]["implementation.implementer"][0]["model"] = "model-a-20261001"
    m = machine(book)
    m.run("P-001")
    assert m.provider("model-a-20261001") == "test"
    assert [e["model"] for e in _steps(m)] == ["foreign-1"]


@pytest.mark.parametrize("ran", ["model-b", "foreign-0-small"])
def test_di84_k4_error_case_silent_fallback_does_not_count(project, project_dir, machine, ran):
    _configure(project_dir, catalog=_catalog_with_second_family(), roles={"second_reviewer": True})
    book = _script()
    book["steps"]["second_review.second_reviewer"][0]["model"] = ran
    m = machine(book)
    m.run("P-001")
    waits = m.package_state("P-001")["waits"]
    assert waits["reason"] == "not_evidenced" and ran in waits["text"]
