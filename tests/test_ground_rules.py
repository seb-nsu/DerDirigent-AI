"""DI-66: shared ground rules in every assignment; packages of the release target first."""

from __future__ import annotations

from dirigent.executor.mock import Mock

from conftest import git


def test_di66_k1_each_assignment_carries_the_ground_rules(project, machine, monkeypatch):
    texts = []
    original = Mock.execute

    def record(self, assignment, book=None):
        texts.append(assignment.text)
        return original(self, assignment, book)

    monkeypatch.setattr(Mock, "execute", record)
    machine().run("P-001")
    assert texts
    for text in texts:
        assert "## Ground rules" in text and "Decisions of the human apply" in text
        assert text.index("## Ground rules") < text.index("## Package P-001")


def test_di66_k2_package_of_release_target_comes_first(project, project_dir, machine):
    (project_dir / "docs" / "backlog.csv").write_text(
        "id;story;akzeptanzkriterien;groesse;risiko;ziel;abhaengig;status\n"
        'P-001;Nebenbei;"K1 a; Fehlerfall: b";klein;niedrig;nein;;offen\n'
        'P-002;Für das Ziel;"K1 a; Fehlerfall: b";klein;niedrig;ja;;offen\n', encoding="utf-8")
    git(project_dir, "commit", "-qam", "zwei Pakete")
    assert machine().pull().id == "P-002"
