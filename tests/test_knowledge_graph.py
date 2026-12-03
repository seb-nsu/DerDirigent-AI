"""DI-61: knowledge graph from journal and lessons."""

from __future__ import annotations

import json

import pytest

from dirigent import lessons, knowledge_graph
from dirigent.backlog import Package
from dirigent.board_service import Service
from dirigent.cli import main
from dirigent.common import DirigentError

HEAD = {"Host": "127.0.0.1:8765"}


def _finding_enter(m, package="P-001", key_id="Q-1", location="calculator.py:3"):
    m.e("finding", package=package, finding={"key_id": key_id, "role": "quality", "kind": "rule", "severity": "important",
                                      "blocked": False, "case": "Gleitkomma nicht bedacht", "location": location,
                                      "cause": "context", "proposal": "prüfen", "status": "open"})


def test_di61_k1_nodes_and_edges_off_journal_and_lessons(project, machine):
    m = machine()
    m.run("P-001")
    _finding_enter(m)
    lessons.new(project, "Summen mit Gleitkomma prüfen", evidence="P-001 Q-1", keywords_listing=["summe"])
    m2 = machine()
    g = knowledge_graph.build(m2)
    edges = set(g.edges)
    assert ("package:P-001", "changes", "file:calculator.py") in edges
    assert ("finding:P-001/Q-1", "found_in", "package:P-001") in edges
    assert ("finding:P-001/Q-1", "concerns", "file:calculator.py") in edges
    assert ("lesson:L-01", "arose_from", "finding:P-001/Q-1") in edges
    assert ("lesson:L-01", "concerns", "file:calculator.py") in edges
    assert ("lesson:L-01", "keyword", "word:summe") in edges
    data = json.loads(g.json())
    assert data["format"] == 1 and {k["kind"] for k in data["nodes"]} >= {"package", "file", "finding", "lesson", "word"}
    diagram = g.mermaid()
    assert diagram.startswith("flowchart LR") and "-- arose_from -->" in diagram and "word:" not in diagram


def test_di61_k2_use_in_assignment_becomes_edge(project, machine):
    lessons.new(project, "Summen mit Gleitkomma testen", keywords_listing=["summe"])
    m = machine()
    m.run("P-001")
    chosen = [e for e in m.events() if e["kind"] == "lessons_chosen"]
    assert chosen and chosen[0]["lessons"] == ["L-01"]
    assert ("lesson:L-01", "used_in", "package:P-001") in knowledge_graph.build(m).edges


def test_di61_k3_neighbors_in_graph_raise_lesson_without_keyword_hits():
    g = knowledge_graph.Graph()
    g.edge(g.nodes_new("lesson", "L-01"), "concerns", g.nodes_new("file", "src/numerics.py"))
    g.edge(g.nodes_new("lesson", "L-02"), "concerns", g.nodes_new("file", "src/other.py"))
    package = Package(id="P-009", story="Rundung korrigieren", criteria=["Ergebnis stimmt"], area=["src/numerics*"])
    bonus = knowledge_graph.neighbors(g, package)
    assert bonus == {"L-01": knowledge_graph.NEIGHBOR_BONUS}
    snapshot = {
        "L-01": {"id": "L-01", "status": "confirmed", "applies": "Dezimalwerte nie als float", "keywords": ["decimal"]},
        "L-02": {"id": "L-02", "status": "confirmed", "applies": "Logs ohne Namen", "keywords": ["logs"]},
    }
    assert lessons.selection(snapshot, "Rundung korrigieren Ergebnis stimmt") == []
    assert [e["id"] for e in lessons.selection(snapshot, "Rundung korrigieren Ergebnis stimmt", bonus=bonus)] == ["L-01"]


def test_di61_error_case_broken_hash_chain_yields_no_graph(project, machine):
    m = machine()
    m.run("P-001")
    path = project.journal.path
    lines = path.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["kind"] = "idea"
    lines[0] = json.dumps(first)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(DirigentError):
        knowledge_graph.build(machine())


def test_di61_command_and_overview(project, machine, capsys):
    m = machine()
    m.run("P-001")
    lessons.new(project, "Summen mit Gleitkomma testen", keywords_listing=["summe"])
    assert main(["knowledge", "demo"]) == 0
    assert "L-01 (confirmed)" in capsys.readouterr().out
    assert main(["knowledge", "demo", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["format"] == 1
    assert main(["knowledge", "demo", "--format", "mermaid"]) == 0
    assert capsys.readouterr().out.startswith("flowchart LR")
    text = Service(["demo"]).edit("GET", "/project?name=demo", HEAD)[2]
    assert "<h2>Knowledge graph</h2>" in text and "L-01" in text
