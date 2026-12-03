"""Ideas from founder-skill: swarm stage, verdict of the numbers, playbook business_idea."""

from __future__ import annotations

import json

import pytest

from conftest import git

import importlib.util
from pathlib import Path

from dirigent import swarm

# The domain logic belongs to the playbook, not to the core (DI-48).
_PATH = Path(__file__).parent.parent / "dirigent" / "playbooks" / "business_idea" / "tools" / "business.py"
_SPEC = importlib.util.spec_from_file_location("business", _PATH)
business = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(business)
from dirigent.playbook import Playbook
from dirigent.common import DirigentError

PERSONAS = {"features": {"budget": ["tight", "medium"], "age": [{"value": "young", "weight": 3}, "old"]}}
FIELDS = {"buys": "yes_no", "max_price": "numeric", "objection": "text"}


def test_personas_same_seed_value_same_personas():
    a = swarm.personas_draw(PERSONAS, 50, 7)
    assert a == swarm.personas_draw(PERSONAS, 50, 7)
    assert a != swarm.personas_draw(PERSONAS, 50, 8)
    assert a[0]["key_id"] == "P001" and a[-1]["key_id"] == "P050"
    young = sum(1 for p in swarm.personas_draw(PERSONAS, 400, 1) if p["features"]["age"] == "young")
    assert 240 < young < 360  # weight 3 to 1
    with pytest.raises(DirigentError):
        swarm.personas_draw(PERSONAS, 0, 1)


def test_answer_verify_and_tally():
    assert swarm.answer_verify(None, FIELDS) == (False, "no JSON block")
    assert not swarm.answer_verify({"buys": "yes", "max_price": 3, "objection": ""}, FIELDS)[0]
    assert not swarm.answer_verify({"buys": True, "max_price": True, "objection": ""}, FIELDS)[0]
    personas = swarm.personas_draw(PERSONAS, 4, 1)
    answers = {
        "P001": {"buys": True, "max_price": 5, "objection": "Price"},
        "P002": {"buys": False, "max_price": 2, "objection": "price "},
        "P003": {"buys": True, "max_price": 4, "objection": "Trust"},
        "P004": None,
    }
    z = swarm.tally(answers, FIELDS, personas)
    assert (z["count"], z["answers"], z["absent"]) == (4, 3, 1)
    assert z["fields"]["buys"] == {"yes": 2, "no": 1, "share_yes": 0.6667}
    assert z["fields"]["max_price"]["median"] == 4
    assert z["fields"]["objection"]["most_common"][0] == ("price", 2)
    assert sum(v["of"] for v in z["by_feature"]["budget"].values()) == 3
    assert swarm.threshold_verify(z, {"field": "buys", "share_at_least": 0.5})[0] is True
    assert swarm.threshold_verify(z, {"field": "buys", "share_at_least": 0.8})[0] is False
    assert swarm.threshold_verify(z, None) == (None, "")
    assert "They are not customers" in swarm.report("G-1", "panel", z, "", 1)


def test_personas_outside_of_projects_forbidden(tmp_path):
    with pytest.raises(DirigentError, match="outside"):
        swarm.personas_load({"personas": "../secret.json"}, tmp_path, tmp_path)


NUMERICS = {"price": 4.5, "variable_cost": 1.4, "fixed_costs_month": 6000, "units_month": 2600, "startup_costs": 25000}


def test_verdict_the_numerics():
    assert business.compute(NUMERICS)["verdict"] == business.PROFITABLE
    minus = business.compute({**NUMERICS, "units_month": 1000})
    assert minus["verdict"] == business.STILL_NOT and "break-even at 1936" in minus["reasons"][0]
    assert business.compute({**NUMERICS, "variable_cost": 5})["verdict"] == business.STILL_NOT
    slow = business.compute({**NUMERICS, "startup_costs": 100000})
    assert slow["verdict"] == business.STILL_NOT and "months" in slow["reasons"][0]
    missing = business.compute({"price": 4.5, "variable_cost": "cheaper"})
    assert missing["verdict"] == business.INCOMPLETE and "variable_cost" in missing["missing"]
    panel = {"count": 10, "answers": 9, "fields": {"max_price": {"median": 3.0}, "buys": {"share_yes": 0.3}}}
    assert business.compute(NUMERICS, panel)["verdict"] == business.STILL_NOT


def test_verdict_the_numerics_return_codes(tmp_path):
    (tmp_path / "z.json").write_text(json.dumps(NUMERICS))
    assert business.main([str(tmp_path / "z.json"), "--output", str(tmp_path / "off")]) == 0
    assert "profitable" in (tmp_path / "off" / "verdict.md").read_text()
    (tmp_path / "y.json").write_text("{}")
    assert business.main([str(tmp_path / "y.json")]) == 2
    assert business.main([str(tmp_path / "missing.json")]) == 2


BUSINESS_BACKLOG = (
    "id;story;akzeptanzkriterien;groesse;risiko;ziel;abhaengig;status\n"
    'G-001;Mittagskaffee zum Mitnehmen;"K1 Kunde: Berufstätige in der Innenstadt; K2 Zahlen mit Urteil";klein;niedrig;ja;;offen\n'
)


def _answer(buys: bool, price: float, objection: str) -> dict:
    block = json.dumps({"buys": buys, "max_price": price, "objection": objection})
    return {"note": f"Ich bin diese Person.\n\n```json\n{block}\n```\n"}


def _business(project_dir, panel, numerics=None):
    file = project_dir / "dirigent.json"
    data = json.loads(file.read_text())
    data["playbook"] = "business_idea"
    file.write_text(json.dumps(data))
    (project_dir / "docs" / "backlog.csv").write_text(BUSINESS_BACKLOG, encoding="utf-8")
    git(project_dir, "commit", "-qam", "Geschäftsidee")
    return {
        "cost": 0.01,
        "steps": {
            "sharpen.idea_owner": [{"files": {
                "docs/idea/idea.md": "# Mittagskaffee\n\n## Annahmen\n- Preis geschätzt\n",
                "docs/idea/numbers.json": json.dumps(numerics or NUMERICS)}}],
            "review_round": [{"verdict": "viable", "findings": []}],
            "panel.buyer": panel,
            "acceptance.reality-checker": [{"verdict": "accepted", "reasoning": {"K1": "idea.md", "K2": "verdict.md"}}],
        },
    }


def test_business_idea_running_until_to_real_test(machine, project_dir, project):
    panel = [_answer(i % 2 == 0, 5 + i % 3, "Price" if i % 2 else "nobody") for i in range(19)] + [{"note": "broken"}]
    m = machine(_business(project_dir, panel))
    result = m.run("G-001")
    assert result.result == "waits", result
    ps = m.package_state("G-001")
    assert ps["waits"]["reason"] == "real_test", ps["waits"]
    events = project.journal.read()
    sch = [e for e in events if e["kind"] == "swarm"]
    assert len(sch) == 1 and sch[0]["count"] == 20 and sch[0]["answers"] == 19 and sch[0]["absent"] == 1
    assert sch[0]["threshold_reached"] is True and sch[0]["commit"]
    started = {e["role"] for e in events if e["kind"] == "step_started" and e["stage"] == "panel"}
    assert started == {f"buyer#P{i:03d}" for i in range(1, 21)}
    # competition only runs from planning P2 on
    assert not any(e.get("stage") == "competition" and e["kind"] == "step_started" for e in events)
    folder = m.workdir("G-001")
    assert json.loads((folder / "docs/idea/panel.json").read_text())["answers"] == 19
    assert "profitable" in (folder / "docs/idea/verdict.md").read_text()
    assert (project.store / "swarm" / "G-001-panel.md").exists()
    assert m.approve("G-001") == "approved"
    assert m.run("G-001").result == "completed"


def test_swarm_under_the_threshold_sharpens_after(machine, project_dir, project):
    panel = [_answer(False, 2, "zu teuer")]
    m = machine(_business(project_dir, panel))
    result = m.run("G-001")
    assert result.result == "waits"
    rework = [e for e in project.journal.read() if e["kind"] == "rework"]
    assert rework and rework[0]["check"] == "panel" and "threshold" in rework[0]["text"]
    assert m.package_state("G-001")["waits"]["reason"] == "three_rounds"


def test_numerics_still_not_goes_back(machine, project_dir, project):
    panel = [_answer(True, 9, "nobody")]
    m = machine(_business(project_dir, panel, {**NUMERICS, "units_month": 100}))
    m.run("G-001")
    rework = [e for e in project.journal.read() if e["kind"] == "rework"]
    assert rework and rework[0]["check"] == "numbers" and "not_yet" in rework[0]["text"]


def test_swarm_needs_fields():
    flow = Playbook.load("business_idea")
    panel = flow.stage("panel")
    assert panel.type_ == "swarm" and panel.raw["result"] == "docs/idea/panel.json"
