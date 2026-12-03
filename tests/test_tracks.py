"""DI-62: tracks refactor and performance; way back of the traceability to the tests (finding from the Haiku trial run)."""

from __future__ import annotations

import json
import sys

import pytest

from dirigent import tracks
from dirigent.common import DirigentError

from conftest import CODE, TEST_CODE, script_good, git

BACKLOG_TRACK = (
    "id;story;akzeptanzkriterien;groesse;risiko;ziel;abhaengig;status;weg\n"
    'P-001;Summe umbauen;"K1 Verhalten von summe bleibt gleich; Fehlerfall: Text statt Zahl löst weiter TypeError aus";'
    "klein;niedrig;ja;;offen;{track}\n"
)
REFACTORED = CODE.replace("return a + b", "ergebnis = a + b\n    return ergebnis")


def _prepare(project_dir, track: str, **settings) -> None:
    (project_dir / "docs" / "backlog.csv").write_text(BACKLOG_TRACK.format(track=track), encoding="utf-8")
    (project_dir / "calculator.py").write_text(CODE, encoding="utf-8")
    file = project_dir / "dirigent.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    data.update(settings)
    file.write_text(json.dumps(data), encoding="utf-8")
    git(project_dir, "add", "-A")
    git(project_dir, "commit", "-q", "-m", f"baseline for track {track}")


def _script(implementation: dict) -> dict:
    book = script_good()
    book["steps"]["implementation.implementer"] = [implementation]
    return book


def _evidence_items(m, kind):
    return [e for e in m.events() if e["kind"] == "evidence" and e.get("evidence_kind") == kind]


def test_di62_k1_refactor_with_green_characterization_tests_passes(project, project_dir, machine):
    _prepare(project_dir, "refactor")
    m = machine(_script({"files": {"calculator.py": REFACTORED}}))
    result = m.run("P-001")
    assert result.result == "waits", result
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"
    characterization = _evidence_items(m, "characterization")
    assert characterization and characterization[-1]["result"] == "passed"


def test_di62_k2_error_case_refactor_changes_characterization_tests(project, project_dir, machine):
    _prepare(project_dir, "refactor")
    changed = TEST_CODE.replace("summe(2, 3) == 5", "summe(2, 3) == 5 or True")
    m = machine(_script({"files": {"calculator.py": REFACTORED, "tests/test_calculator.py": changed}}))
    m.run("P-001")
    after = [e for e in m.events() if e["kind"] == "rework"]
    assert after and "characterization tests changed after recording" in after[0]["text"]
    assert not [e for e in m.events() if e["kind"] == "hold" and e.get("reason") == "check_changed"]


def test_di62_k3_refactor_tests_red_at_old_snapshot(project, project_dir, machine):
    (project_dir / "docs" / "backlog.csv").write_text(BACKLOG_TRACK.format(track="refactor"), encoding="utf-8")
    git(project_dir, "add", "-A")
    git(project_dir, "commit", "-q", "-m", "ohne Code")  # calculator.py is missing on the old snapshot
    m = machine(_script({"files": {"calculator.py": CODE}}))
    m.run("P-001")
    assert _evidence_items(m, "characterization")[0]["result"] == "failed"


MEASURE = "import pathlib\nprint('Antwortzeit ms', pathlib.Path('value.txt').read_text().strip())\n"


@pytest.mark.parametrize("after,passed", [("50", True), ("101", False)])
def test_di62_k4_performance_measures_previously_and_after(project, project_dir, machine, after, passed):
    (project_dir / "measure.py").write_text(MEASURE, encoding="utf-8")
    (project_dir / "value.txt").write_text("100\n", encoding="utf-8")
    _prepare(project_dir, "performance", measure_command=[sys.executable, "measure.py"], measurement={"runs": 3})
    m = machine(_script({"files": {"value.txt": after + "\n"}}))
    m.run("P-001")
    measurement = _evidence_items(m, "measurement")[0]
    assert measurement["values_before"] == [100.0, 100.0, 100.0]
    assert measurement["values_after"] == [float(after)] * 3
    assert (measurement["result"] == "passed") is passed


def test_di62_performance_without_measure_command_holds_in_preflight_check(project, project_dir, machine):
    _prepare(project_dir, "performance")
    result = machine(preflight=True).run("P-001")
    assert result.result == "obstacle" and "measure_command" in result.text


def test_di62_numeric_and_unknown_track():
    assert tracks.numeric("Median: 12,5 ms\ndone 3.25") == 3.25
    with pytest.raises(DirigentError):
        tracks.numeric("keine Zahl")
    from dirigent.backlog import from_row
    with pytest.raises(DirigentError, match="track"):
        from_row({"id": "X", "story": "s", "criteria": "k", "track": "faster"})


def test_traceability_missing_goes_back_on_the_tests(project, project_dir, machine):
    file = project_dir / "dirigent.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    data["traceability"] = {"required": True}
    file.write_text(json.dumps(data), encoding="utf-8")
    git(project_dir, "commit", "-qam", "Rückverfolgung Pflicht")
    named = TEST_CODE.replace("def test_k1_summe", "def test_p001_k1_summe").replace(
        "def test_fehlerfall_text", "def test_p001_k2_fehlerfall_text")
    book = script_good()
    book["steps"]["tests.test_author"] = [{"files": {"tests/test_calculator.py": TEST_CODE}},
                                           {"files": {"tests/test_calculator.py": named}}]
    m = machine(book)
    result = m.run("P-001")
    assert result.result == "waits", result
    # The test author's tests do not count as a check changed by the implementer (finding from the Haiku trial run).
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"
    stages = [e["stage"] for e in m.events() if e["kind"] == "stage_reached"]
    assert stages[:7] == ["tests", "implementation", "evidence", "tests", "implementation", "evidence", "review"]
    after = [e for e in m.events() if e["kind"] == "rework"]
    assert len(after) == 1 and "traceability" in after[0]["text"]
    back = [b for b in _evidence_items(m, "traceability")]
    assert [b["result"] for b in back] == ["failed", "passed"]
