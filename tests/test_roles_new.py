"""DI-78: further review roles to switch on: documentation, ai-code, architecture, legacy, model_check."""

from __future__ import annotations

import json

import pytest

from conftest import script_good, git

NEW = ["documentation", "ai-code", "architecture", "legacy", "model_check"]


@pytest.mark.parametrize("role", NEW)
def test_di78_k1_role_is_optional_with_own_core(project, machine, role):
    flow = machine().flow
    assert flow.roles[role]["optional"] is True
    text = flow.role_text(role)
    assert "`cause`" in text
    assert ("Perspective" in text) == (role != "documentation")  # documentation is own text without a template
    review = next(s for s in flow.stages if s.name == "review")
    assert role in review.roles and role not in flow.roles_for(review, "full")


def test_di78_k2_enabled_running_the_role_in_review(project, project_dir, machine):
    file = project_dir / "dirigent.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    data["roles"] = {"ai-code": True}
    file.write_text(json.dumps(data), encoding="utf-8")
    git(project_dir, "commit", "-qam", "ki-code an")
    m = machine(script_good())
    m.run("P-001")
    roles = {e["role"] for e in m.events() if e["kind"] == "step_finished" and e.get("stage") == "review"}
    assert "ai-code" in roles and "documentation" not in roles


def test_di78_k3_error_case_only_docs_changed_lets_ai_code_off(project, machine):
    flow = machine().flow
    assert "*.md" in flow.roles["ai-code"]["dropped_if_only"]
    assert "dropped_if_only" not in flow.roles["documentation"]
