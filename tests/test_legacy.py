"""DI-79: names from before version 1.0 keep working (keys, values, commands, files)."""

from __future__ import annotations

import json
import sys

from conftest import git

from dirigent import cli, legacy, migrate, stop
from dirigent.playbook import Playbook
from dirigent.project import Project


def test_di79_k1_old_project_file_keys_and_values_apply(project, project_dir, machine):
    (project_dir / "dirigent.json").write_text(json.dumps({
        "name": "demo",
        "pruefbefehl": [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        "katalog": "catalog.json",
        "strenge": "leicht",
        "ablaufpaket": "software",
        "pull_request": {"oeffnen": False},
        "zeitlimit_sekunden": 120,
        "uebergabe": {"aus": True},
    }), encoding="utf-8")
    git(project_dir, "commit", "-q", "-am", "old names")
    m = machine()
    assert m.settings["check_command"][-1] == "no:cacheprovider" and m.strictness() == "light"
    assert m.run("P-001").result == "waits"
    # "aus" means off: no handoff written
    assert not (project_dir / "docs" / "handoff").exists()


def test_di79_k2_translate_keys_and_values():
    old = {"wartet": {"grund": "abnahme_bestaetigen", "bis": "2026-12-01T00:00:00Z"},
           "lektionen": {"aus": True, "anzahl": 2}, "groesse": "klein"}
    assert legacy.translate(old) == {"waits": {"reason": "acceptance_confirm", "until": "2026-12-01T00:00:00Z"},
                                     "lessons": {"off": True, "count": 2}, "size": "small"}
    assert legacy.name("not an old name") == "not an old name"


def test_di79_k3_old_playbook_names_load():
    assert Playbook.load("spiel").name == "game"
    assert Playbook.load("geschaeftsidee").name == "business_idea"


def test_di79_k4_old_commands_are_aliases(project, capsys):
    assert cli.main(["optionen", "demo"]) == 0
    assert "Playbook software" in capsys.readouterr().out


def test_di79_k5_error_case_old_stop_files_still_hold(project, home):
    old = home / "stopp"
    old.mkdir(parents=True)
    (old / "_alle.json").write_text(json.dumps({"grund": "old stop"}), encoding="utf-8")
    assert stop.stop_active("demo")
    stop.lift([Project.load("demo")], all_=True)
    assert not stop.stop_active("demo")
    (old / "demo.json").write_text("{}", encoding="utf-8")
    assert stop.stop_active("demo")


def test_di79_home_folder_moves_once_and_keeps_the_stop(tmp_path):
    base = tmp_path / "old_home"
    (base / "stopp").mkdir(parents=True)
    (base / "stopp" / "_alle.json").write_text(json.dumps({"grund": "x", "bereich": "alle"}), encoding="utf-8")
    (base / "projekte.json").write_text(json.dumps({"demo": {"pfad": "/x"}}), encoding="utf-8")
    changed = migrate.home_folder(base)
    assert "stopp -> stop" in changed and "stop/_alle.json -> stop/_all.json" in changed
    assert json.loads((base / "stop" / "_all.json").read_text()) == {"reason": "x", "area": "all"}
    assert json.loads((base / "projects.json").read_text()) == {"demo": {"path": "/x"}}
    assert migrate.home_folder(base) == []


def test_di79_project_folder_moves_flow_files(tmp_path):
    (tmp_path / "docs" / "ablauf").mkdir(parents=True)
    (tmp_path / "docs" / "ablauf" / "lektionen.jsonl").write_text("", encoding="utf-8")
    changed = migrate.project_folder(tmp_path)
    assert "docs/ablauf -> docs/flow" in changed
    assert (tmp_path / "docs" / "flow" / "lessons.jsonl").exists()


def test_di79_playbook_folder_converts_files_and_paths(tmp_path, capsys):
    folder = tmp_path / "own"
    (folder / "rollen").mkdir(parents=True)
    (folder / "rollen" / "umsetzer.md").write_text("# Implementer\n", encoding="utf-8")
    (folder / "paket.json").write_text(json.dumps({
        "name": "own", "version": "1",
        "rollen": {"umsetzer": {"text": "rollen/umsetzer.md"}},
        "stationen": [{"name": "umsetzung", "typ": "ausfuehrung", "rollen": ["umsetzer"]}],
    }), encoding="utf-8")
    assert cli.main(["migrate", "--playbook", str(folder)]) == 0
    assert "paket.json -> package.json" in capsys.readouterr().out
    data = json.loads((folder / "package.json").read_text())
    assert data["roles"]["implementer"]["text"] == "roles/implementer.md"
    assert data["stages"][0] == {"name": "implementation", "type": "execution", "roles": ["implementer"]}
    assert (folder / "roles" / "implementer.md").is_file() and not (folder / "rollen").exists()
    assert cli.main(["migrate", "--playbook", str(folder)]) == 0  # second time: nothing to do


def test_di79_handoff_in_german_format(project, project_dir, machine):
    settings = json.loads((project_dir / "dirigent.json").read_text())
    (project_dir / "dirigent.json").write_text(json.dumps({**settings, "handoff": {"format": "de"}}), encoding="utf-8")
    git(project_dir, "commit", "-q", "-am", "german handoff")
    machine().run("P-001")
    folder = project_dir / "docs" / "uebergabe"
    text = next(folder.glob("*-dirigent-p-001.md")).read_text(encoding="utf-8")
    assert text.startswith("# Übergabe ") and "## Geändert" in text and "- Zustand: " in text
    assert "Teilweise erledigt – " in text and (folder / "AKTUELL.md").is_file()
