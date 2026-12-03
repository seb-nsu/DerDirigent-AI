"""Further playbooks: game (with a playtest by you) and documentation."""

from __future__ import annotations

import json

import pytest

from conftest import script_good, git

from dirigent.playbook import Playbook


def _migrate(folder, package, backlog=None):
    file = folder / "dirigent.json"
    data = json.loads(file.read_text())
    data["playbook"] = package
    file.write_text(json.dumps(data))
    if backlog:
        (folder / "docs" / "backlog.csv").write_text(backlog, encoding="utf-8")
    git(folder, "commit", "-qam", f"playbook {package}")


@pytest.mark.parametrize("name", ["software", "game", "documentation", "business_idea"])
def test_packages_load_and_roles_have_texts(name):
    flow = Playbook.load(name)
    for stage in flow.stages:
        for role in stage.roles:
            assert flow.role_text(role).strip(), f"{name}/{role} without text"
    for stage in flow.stages:
        if stage.raw.get("other_model_as"):
            assert stage.raw["other_model_as"] in flow.work_stages


def test_game_holds_to_playtest_and_running_after_approval_next(machine, project_dir, project):
    _migrate(project_dir, "game")
    m = machine()
    result = m.run("P-001")
    assert result.result == "waits", result
    ps = m.package_state("P-001")
    assert ps["waits"]["reason"] == "playtest" and "Not yet played by any human" in ps["waits"]["text"]
    review = {e["role"] for e in project.journal.read() if e["kind"] == "step_started" and e["stage"] == "review"}
    assert review <= {"game-designer", "gameplay-scripter", "level-designer", "narrative-designer", "technical-artist"} and review
    assert m.approve("P-001") == "approved"
    result = m.run("P-001")
    assert result.result == "waits"
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"


DOCS_BACKLOG = (
    "id;story;akzeptanzkriterien;groesse;risiko;ziel;abhaengig;status\n"
    'D-001;Anleitung zum Start;"K1 Leser: neue Entwickler finden in docs/start.md den Befehl zum Testen";klein;niedrig;ja;;offen\n'
    'D-002;Ohne Leser;"K1 irgendwas";klein;niedrig;;;offen\n'
)


def test_docs_writes_only_docs_and_measures_the_work(machine, project_dir, project):
    _migrate(project_dir, "documentation", DOCS_BACKLOG)
    script = script_good()
    script["steps"]["write.author"] = [{"files": {"docs/start.md": "# Start\n\n`python -m pytest`\n"}}]
    m = machine(script)
    assert m.run("D-001").result == "waits"
    ps = m.package_state("D-001")
    assert ps["waits"]["reason"] == "acceptance_confirm", ps["waits"]
    assert m._work_paths("D-001") == ["docs/start.md"]
    # the intake gate of documentation requires a named reader
    assert "reader" in " ".join(m.run("D-002").text for _ in [0])


def test_docs_writes_code_is_a_violation(machine, project_dir, project):
    _migrate(project_dir, "documentation", DOCS_BACKLOG)
    script = script_good()
    script["steps"]["write.author"] = [{"files": {"calculator.py": "x = 1\n"}}] * 9
    m = machine(script)
    m.run("D-001")
    finished = [e for e in project.journal.read() if e["kind"] == "step_finished" and e.get("stage") == "write"]
    assert finished and all(e["status"] != "ok" for e in finished)
    assert not (m.workdir("D-001") / "calculator.py").exists()


def test_security_role_gets_checklist_after_attack_classes():
    package = Playbook.load("software")
    text = package.role_text("security")
    assert text.startswith("# Security checker")
    assert "Checklist by attack classes" in text and "AI and agents" in text
    assert "attack classes" not in package.role_text("quality")


def test_catalog_private_repositories_only_approved_provider():
    from pathlib import Path

    catalog = json.loads((Path(__file__).parent.parent / "dirigent" / "catalog" / "catalog.json").read_text(encoding="utf-8"))
    for entry in catalog["entries"]:
        assert entry["private_allowed"] == (entry["provider"] in ("anthropic", "google")), entry["name"]
