"""DI-76: best-of-N, several implementations with different models; the code chooses."""

from __future__ import annotations

import json

from conftest import CODE, CATALOG, script_good, git

from dirigent import variants

LANG = CODE + "\n\n# Zusatz\n" + "\n".join(f"VALUE_{i} = {i}" for i in range(20)) + "\n"
WRONG = "def summe(a, b):\n    return a - b\n"


def _configure(folder, spec, second_model=True):
    file = folder / "dirigent.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    data["variants"] = spec
    file.write_text(json.dumps(data), encoding="utf-8")
    if second_model:
        catalog = json.loads(json.dumps(CATALOG))
        catalog["entries"].append({**catalog["entries"][1], "name": "c-standard", "model": "model-c", "provider": "other"})
        (folder / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    git(folder, "commit", "-qam", "Variants")


def _book(*codes):
    book = script_good()
    book["steps"]["implementation.implementer"] = [{"files": {"calculator.py": c}, "note": "Implemented."} for c in codes]
    return book


def test_di76_k1_selection_without_model():
    v = [{"no": 1, "green": True, "lines": 40}, {"no": 2, "green": True, "lines": 5}, {"no": 3, "green": False, "lines": 1}]
    assert variants.choose(v) == 2
    assert variants.choose([{"no": 1, "green": False, "lines": 3}, {"no": 2, "green": False, "lines": 3}]) == 1
    settings = {"variants": {"count": 3, "from_risk": "high"}}
    assert variants.count(settings, "implementation", "high") == 3
    assert variants.count(settings, "implementation", "low") == 0 and variants.count(settings, "tests", "high") == 0
    assert variants.count({}, "implementation", "high") == 0


def test_di76_k2_smaller_green_variant_with_other_model(project, project_dir, machine):
    _configure(project_dir, {"count": 2, "from_risk": "low"})
    m = machine(_book(LANG, CODE))
    assert m.run("P-001").result == "waits"
    event = next(e for e in m.events() if e["kind"] == "variants")
    assert event["chosen"] == 2
    first, second = event["variants"]
    assert first["green"] and second["green"] and second["lines"] < first["lines"]
    assert first["entry"] != second["entry"]
    folder = m.workdir("P-001")
    assert (folder / "calculator.py").read_text(encoding="utf-8") == CODE
    assert git(folder, "rev-parse", variants.ref("P-001", 1)).strip() == first["commit"]
    # state: the model of the chosen variant applies for the rule of the acceptance
    assert m.package_state("P-001")["models"]["implementation"] == m.package_state("P-001")["variants"]["variants"][1]["model"]
    assert "chosen V2" in m.pr_text(next(p for p in m.packages() if p.id == "P-001"))


def test_di76_k3_error_case_red_variant_loses(project, project_dir, machine):
    _configure(project_dir, {"count": 2, "from_risk": "low"})
    m = machine(_book(WRONG, LANG))
    m.run("P-001")
    event = next(e for e in m.events() if e["kind"] == "variants")
    assert event["chosen"] == 2 and not event["variants"][0]["green"]
    assert any(e["kind"] == "evidence" and e.get("evidence_kind") == "check_command" and e["result"] == "passed"
               for e in m.events())


def test_di76_k4_without_second_model_a_variant_and_off_under_risk(project, project_dir, machine):
    _configure(project_dir, {"count": 2, "from_risk": "low"}, second_model=False)
    m = machine(_book(CODE))
    m.run("P-001")
    event = next(e for e in m.events() if e["kind"] == "variants")
    assert [v["no"] for v in event["variants"]] == [1]
    assert any(e["kind"] == "notice" and "no further model for variant 2" in e["text"] for e in m.events())


def test_di76_k5_off_at_low_risk(project, project_dir, machine):
    _configure(project_dir, {"count": 2})
    m = machine(_book(CODE))
    m.run("P-001")
    assert not any(e["kind"] == "variants" for e in m.events())
