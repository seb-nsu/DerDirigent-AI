"""Switches, lessons, knowledge, net, traceability, handoff and role import (DI-49 to DI-56)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from dirigent import lessons, retro, roles_import
from dirigent.playbook import Playbook
from dirigent.executor.agents import ClaudeCode
from dirigent.executor.mock import Mock
from dirigent.executor.contract import Assignment
from dirigent.common import DirigentError
from dirigent.project import Project
from dirigent.gates import traceability_verify

from conftest import CODE, script_good, git


def _configure(folder: Path, **values) -> None:
    file = folder / "dirigent.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    data.update(values)
    file.write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def assignments(monkeypatch):
    listing: list[tuple[str, str, str]] = []
    original = Mock.execute

    def record(self, assignment, book=None):
        listing.append((assignment.stage, assignment.role, assignment.text))
        return original(self, assignment, book)

    monkeypatch.setattr(Mock, "execute", record)
    return listing


# DI-49 Schalter -------------------------------------------------------------------


def test_phase_off_lets_the_stage_off(project, project_dir, machine, assignments):
    _configure(project_dir, phases={"review": False})
    result = machine().run("P-001")
    assert result.result in ("completed", "waits"), result
    assert not [s for s, _, _ in assignments if s == "review"]
    assert [s for s, _, _ in assignments if s == "acceptance"]


def test_required_stage_lets_self_not_disable(project, project_dir, machine):
    _configure(project_dir, phases={"acceptance": False})
    with pytest.raises(DirigentError, match="is required"):
        machine()


def test_unknown_phase_belongs_the_plugin_and_becomes_skipped(project, project_dir, machine):
    _configure(project_dir, phases={"exploration": False, "backlog": {"tier": "standard"}})
    assert machine().flow.switches.phases_off == set()


def test_role_off_and_unknown_role(project, project_dir, machine):
    _configure(project_dir, roles={"guardrails": False})
    m = machine()
    review = m.flow.stage("review")
    assert m.flow.roles_for(review, "light") == ["security", "quality"]
    _configure(project_dir, roles={"qualitaed": False})
    with pytest.raises(DirigentError, match="did you mean 'quality'"):
        machine()


def test_optional_role_only_if_enabled_and_without_strictness_limit(project, project_dir, machine):
    review = machine().flow.stage("review")
    assert "accessibility" not in machine().flow.roles_for(review, "light")
    _configure(project_dir, roles={"accessibility": True})
    roles = machine().flow.roles_for(review, "light")
    assert roles == ["guardrails", "security", "accessibility"]


def test_enabled_role_running_in_review(project, project_dir, machine, assignments):
    _configure(project_dir, roles={"accessibility": True})
    machine().run("P-001")
    texts = [t for s, r, t in assignments if s == "review" and r == "accessibility"]
    assert texts and "WCAG" in texts[0]


def test_stage_without_roles_dropped(project, project_dir, machine):
    _configure(project_dir, roles={"guardrails": False, "security": False, "quality": False})
    m = machine()
    assert not m.flow.switches.stage_active(m.flow, m.flow.stage("review"))


def test_options_command_shows_the_snapshot(project, project_dir, capsys):
    from dirigent.cli import main

    _configure(project_dir, phases={"research": False}, roles={"privacy": True})
    assert main(["options", "demo"]) == 0
    output = capsys.readouterr().out
    assert "[off] research" in output and "switched off (phases)" in output
    assert "privacy (on)" in output and "accessibility (off)" in output


# DI-50, DI-51 Lektionen ------------------------------------------------------------


def test_lesson_create_confirm_and_last_line_applies(project):
    entry = lessons.new(project, "Summen immer mit Gleitkomma testen", occasion="Fehler bei 0.1 + 0.2",
                            status="proposal")
    assert entry["id"] == "L-01" and entry["format"] == 1
    lessons.status_set(project, "L-01", "confirmed")
    snapshot = lessons.snapshot(project)["L-01"]
    assert snapshot["status"] == "confirmed" and snapshot["occasion"] == "Fehler bei 0.1 + 0.2"
    assert len(lessons.lines(project)) == 2


def test_selection_takes_only_confirmed_and_matching(project):
    lessons.new(project, "Summen mit Gleitkomma testen", keywords_listing=["summe", "gleitkomma"])
    lessons.new(project, "Login braucht Sperre nach Fehlversuchen", keywords_listing=["login"])
    lessons.new(project, "Summe nie runden", keywords_listing=["summe"], status="proposal")
    hits = lessons.selection(lessons.snapshot(project), "Summe zweier Zahlen")
    assert [t["id"] for t in hits] == ["L-01"]


def test_lessons_stand_as_data_in_assignment(project, machine, assignments):
    lessons.new(project, "Summen mit Gleitkomma testen", keywords_listing=["summe"])
    machine().run("P-001")
    text = [t for s, _, t in assignments if s == "implementation"][0]
    assert "## Lessons from earlier packages" in text and "origin=lessons" in text
    assert "L-01 (confirmed): Summen mit Gleitkomma testen" in text


def test_lessons_switchable(project, project_dir, machine, assignments):
    _configure(project_dir, lessons={"off": True})
    lessons.new(project, "Summen mit Gleitkomma testen", keywords_listing=["summe"])
    machine().run("P-001")
    assert all("## Lessons" not in t for _, _, t in assignments)


def test_retro_writes_into_common_format(project, machine):
    m = machine()
    key_id = retro.new(m, "Weniger Runden je Paket", retro.feature_read("rounds_per_package", "<=", 1))
    entry = lessons.snapshot(project)[key_id]
    assert entry["kind"] == "improvement" and entry["status"] == "open" and entry["source"] == "retro"
    assert "rounds_per_package <= 1.0" in entry["evidence"]


def test_context_findings_become_proposal(project):
    finding = {"cause": "context", "location": "calculator.py:4", "case": "Gleitkomma nicht bekannt"}
    state = {"packages": {"P-001": {"findings": {"S-1": {**finding, "key_id": "S-1"}}},
                          "P-002": {"findings": {"Q-1": {**finding, "key_id": "Q-1"},
                                                "Q-2": {"cause": "verdict", "location": "x.py"}}}}}
    new = lessons.context_proposals(project, state)
    assert len(new) == 1 and new[0]["status"] == "proposal" and new[0]["place"] == "calculator.py"
    assert lessons.context_proposals(project, state) == []  # not twice
    # counter check: a single finding is not enough
    state["packages"].pop("P-002")
    lessons.path(project).unlink()
    assert lessons.context_proposals(project, state) == []


# DI-52 wissen.befehl ----------------------------------------------------------------


def test_knowledge_command_delivers_data_in_the_assignment(project, project_dir, machine, assignments):
    script = project_dir / "knowledge.py"
    script.write_text("import sys\nprint('Fundstueck zu: ' + ' '.join(sys.argv[1:]))\n", encoding="utf-8")
    _configure(project_dir, knowledge={"command": [sys.executable, str(script)]})
    m = machine()
    m.run("P-001")
    text = [t for s, _, t in assignments if s == "implementation"][0]
    assert "## Knowledge about the package" in text and "Fundstueck zu: summe zweier zahlen" in text
    assert "origin=knowledge" in text
    assert [e for e in m.events() if e["kind"] == "knowledge" and e["result"] == "ok"]


def test_knowledge_command_error_holds_nothing_on(project, project_dir, machine, assignments):
    _configure(project_dir, knowledge={"command": [sys.executable, "-c", "raise SystemExit(3)"]})
    m = machine()
    result = m.run("P-001")
    assert result.result in ("completed", "waits")
    assert [e for e in m.events() if e["kind"] == "knowledge" and e["result"] == "error"]
    assert all("## Knowledge about the package" not in t for _, _, t in assignments)


def test_knowledge_command_without_shell(project, project_dir, machine, assignments):
    _configure(project_dir, knowledge={"command": "suche --frage | tee x"})
    m = machine()
    m.run("P-001")
    error = [e for e in m.events() if e["kind"] == "knowledge"]
    assert error and "special characters" in error[0]["reason"]


# DI-54 netz ----------------------------------------------------------------------------


def _assignment(tmp_path, **more) -> Assignment:
    return Assignment(step="s", project="p", package="P-1", stage="research", role="researcher", text="x",
                   workdir=tmp_path, note_path=tmp_path / "n.md", write_area=["docs/**"], tier="standard", **more)


def test_claude_code_gets_web_and_mcp_only_with_net(tmp_path):
    without, _ = ClaudeCode().command(_assignment(tmp_path))
    assert "WebSearch" not in " ".join(without) and "--mcp-config" not in without
    with_, _ = ClaudeCode().command(_assignment(tmp_path, net=True, mcp_config=Path(".dirigent-notes/mcp.json"),
                                          mcp_server=["search"]))
    tools = with_[with_.index("--allowedTools") + 1]
    assert tools.endswith(",WebSearch,WebFetch,mcp__search")
    assert with_[with_.index("--mcp-config") + 1] == str(Path(".dirigent-notes/mcp.json"))
    assert "--strict-mcp-config" in with_


def test_net_specs_off_the_main_branch(project, project_dir, machine, tmp_path):
    (project_dir / ".mcp.json").write_text(json.dumps({"mcpServers": {"search": {"command": "x"}}}), encoding="utf-8")
    git(project_dir, "add", ".mcp.json")
    git(project_dir, "commit", "-q", "-m", "mcp")
    m = machine()
    folder = tmp_path / "work"
    specs = m._net_specs("researcher", folder)
    assert specs["net"] is True and specs["mcp_server"] == ["search"]
    assert (folder / specs["mcp_config"]).is_file()
    assert m._net_specs("implementer", folder) == {}
    _configure(project_dir, capabilities={"net": False})
    assert machine()._net_specs("researcher", folder) == {}


# DI-55 Traceability -------------------------------------------------------------------------


def test_traceability_verify(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_p001_k1():\n    pass\n# P-0012 K2\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    assert traceability_verify(tmp_path, "P-001", 2) == ["K2"]  # P-0012 is a different package
    (tmp_path / "tests" / "test_b.py").write_text("# P-001 K2: Fehlerfall\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    assert traceability_verify(tmp_path, "P-001", 2) == []


def test_traceability_in_evidence_gate(project, project_dir, machine):
    _configure(project_dir, traceability={"required": True})
    m = machine()
    m.run("P-001")
    evidence_items = [e for e in m.events() if e["kind"] == "evidence" and e.get("evidence_kind") == "traceability"]
    assert evidence_items and evidence_items[0]["result"] == "failed" and "K1" in evidence_items[0]["reason"]


def test_traceability_green_with_ids(project, project_dir, machine):
    _configure(project_dir, traceability={"required": True})
    d = script_good()
    d["steps"]["tests.test_author"] = [{"files": {"tests/test_calculator.py": (
        "from calculator import summe\n\n\ndef test_p001_k1_summe():\n    assert summe(2, 3) == 5\n\n\n"
        "def test_p001_k2_fehlerfall():\n    import pytest\n    with pytest.raises(TypeError):\n        summe('a', 1)\n")}}]
    m = machine(d)
    m.run("P-001")
    evidence_items = [e for e in m.events() if e["kind"] == "evidence" and e.get("evidence_kind") == "traceability"]
    assert evidence_items and evidence_items[0]["result"] == "passed"


# DI-56 Handoff --------------------------------------------------------------------------------


def test_handoff_after_the_run(project, project_dir, machine):
    result = machine().run("P-001")
    folder = project_dir / "docs" / "handoff"
    current = (folder / "CURRENT.md").read_text(encoding="utf-8")
    file = next(p for p in folder.glob("*-dirigent-p-001.md"))
    assert file.name in current
    text = file.read_text(encoding="utf-8")
    for head in ("- Snapshot: `", "- Phase: ", "- Working directory: clean", "- Check command: `", "- State: ",
                 "## Changed", "## Evidence", "## Decisions", "## Closing", "## Open", "## Next step"):
        assert head in text, head
    word = {"completed": "Done", "waits": "Partly done"}[result.result]
    assert f"- P-001: {word} – " in text
    assert "`calculator.py`" in text


def test_handoff_switchable(project, project_dir, machine):
    _configure(project_dir, handoff={"off": True})
    machine().run("P-001")
    assert not (project_dir / "docs" / "handoff").exists()


# DI-53 Role import -------------------------------------------------------------------------------

PLUGIN_ROLE = """---
name: reality-checker
quelle: agency-agents/testing/testing-reality-checker.md@abc
---

## Rahmen

Eigener Rahmen des Plugins.

---

# Original

## 🧠 Your Identity & Memory
- Skeptical

## 📋 Your Report Template
lang und unnötig

## 🚨 Critical Rules You Must Follow
- Evidence first
"""


def _package_dir(tmp_path) -> Path:
    packages = tmp_path / "packages"
    target = packages / "mini"
    target.mkdir(parents=True)
    (target / "package.json").write_text(json.dumps({"roles": {"reality-checker": {"text": "roles/reality-checker.md",
                                                                                  "source": "agents/rc.md"}}}),
                                     encoding="utf-8")
    return packages


def test_roles_import_takes_only_the_core_with_hash(tmp_path):
    plugin = tmp_path / "plugin"
    (plugin / "agents").mkdir(parents=True)
    (plugin / "agents" / "rc.md").write_text(PLUGIN_ROLE, encoding="utf-8")
    packages = _package_dir(tmp_path)
    messages = roles_import.import_(plugin, packages=packages)
    assert [m.result for m in messages] == ["written"]
    file = packages / "mini" / "roles" / "reality-checker" / "perspective.md"
    text = file.read_text(encoding="utf-8")
    assert "## Your Identity & Memory" in text and "## Critical Rules You Must Follow" in text
    assert "Report Template" not in text and "Eigener Rahmen" not in text
    assert roles_import.origin(file)["source"] == "agents/rc.md"
    assert [m.result for m in roles_import.import_(plugin, verify=True, packages=packages)] == ["unchanged"]
    # drift: the source changes, --verify reports it and writes nothing
    (plugin / "agents" / "rc.md").write_text(PLUGIN_ROLE.replace("Evidence first", "Evidence always"), encoding="utf-8")
    assert [m.result for m in roles_import.import_(plugin, verify=True, packages=packages)] == ["divergent"]
    assert "Evidence first" in file.read_text(encoding="utf-8")


def test_roles_import_rejects_own_roles_from():
    with pytest.raises(DirigentError):
        roles_import.core("---\nname: x\nquelle: eigen\n---\n\nText\n")


def test_bundled_perspectives_are_generated_and_complete():
    """Every role with a source has a generated perspective with a header; the role text appends it."""
    from dirigent.playbook import STANDARD_FOLDER

    found = 0
    for package_file in sorted(STANDARD_FOLDER.glob("*/package.json")):
        flow = Playbook.load(package_file.parent)
        for role, spec in flow.roles.items():
            if not spec.get("source"):
                continue
            file = package_file.parent / "roles" / role / "perspective.md"
            head = roles_import.origin(file)
            assert head and head["source"] == spec["source"], (package_file.parent.name, role)
            assert "## Perspective" in flow.role_text(role)
            found += 1
    assert found >= 12
    assert (STANDARD_FOLDER.parent.parent / "docs" / "licenses" / "agency-agents.txt").is_file()


# DI-58 probe, DI-59 init ----------------------------------------------------------------------


def test_trial_running_until_to_confirmation(tmp_path, home):
    import os

    from dirigent import trial

    lines: list[str] = []
    assert trial.execute(tmp_path / "trial", output=lines.append) == 0
    text = "\n".join(lines)
    assert "waits" in text and "acceptance_confirm" in text and "check_command      passed" in text
    assert os.environ["DIRIGENT_HOME"] == str(home)  # own environment restored
    assert (tmp_path / "trial" / "project" / "docs" / "handoff" / "CURRENT.md").is_file()
    with pytest.raises(DirigentError, match="not empty"):
        trial.execute(tmp_path / "trial", output=lines.append)


def test_init_puts_on_and_added_only(tmp_path):
    from dirigent import init

    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    file, text = init.create(tmp_path)
    assert text == "created"
    data = json.loads(file.read_text(encoding="utf-8"))
    assert data["dirigent"]["check_command"] == ["python", "-m", "pytest", "-q"]
    settings = Project.settings_read(tmp_path)
    flow = Playbook.load("software")
    from dirigent.switches import Switches

    Switches.read(settings, flow)  # notes with _ disturb no switch
    plugin = tmp_path / "other"
    (plugin / ".claude").mkdir(parents=True)
    (plugin / ".claude" / "workflow.json").write_text(json.dumps({"workflow": "product", "strictness": "full"}), encoding="utf-8")
    file, text = init.create(plugin)
    data = json.loads(file.read_text(encoding="utf-8"))
    assert "added" in text and data["workflow"] == "product" and data["strictness"] == "full"
    assert "check_command" not in data["dirigent"]
    assert "unchanged" in init.create(plugin)[1]


def test_codex_web_search_only_with_net(tmp_path):
    from dirigent.executor.agents import Codex

    assert "tools.web_search=true" not in Codex().command(_assignment(tmp_path))[0]
    assert "tools.web_search=true" in Codex().command(_assignment(tmp_path, net=True))[0]
