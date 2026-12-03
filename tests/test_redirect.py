"""DI-73: if all entries of a tier fail technically, the Dirigent redirects upwards once."""

from __future__ import annotations

import json

from conftest import script_good, git

BROKEN = {"status": "error", "reason": "crash according to the script"}


def _book():
    book = script_good()
    book["steps"]["implementation.implementer"] = [BROKEN, BROKEN, BROKEN] + book["steps"]["implementation.implementer"]
    return book


def _entries(m):
    return [e["entry"] for e in m.events() if e["kind"] == "step_started" and e.get("stage") == "implementation"]


def test_di73_k1_after_three_failures_on_higher_tier(project, machine):
    m = machine(_book())
    result = m.run("P-001")
    assert result.result == "waits", result
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"
    entries = _entries(m)
    assert entries[:3] == ["a-standard"] * 3 and entries[3] in ("b-strong", "a-strong")
    assert any("redirected to" in e.get("text", "") for e in m.events() if e["kind"] == "notice")
    # The acceptance still takes another model than the implementation.
    models = {e["stage"]: e["model"] for e in m.events() if e["kind"] == "step_started"}
    assert models["acceptance"] != models["implementation"]


def test_di73_k2_error_case_disabled_holds_on(project, project_dir, machine):
    file = project_dir / "dirigent.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    data["redirect"] = False
    file.write_text(json.dumps(data), encoding="utf-8")
    git(project_dir, "commit", "-qam", "off")
    m = machine(_book())
    m.run("P-001")
    assert m.package_state("P-001")["waits"]["reason"] == "executor"
    assert _entries(m) == ["a-standard"] * 3
