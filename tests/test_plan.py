"""DI-80: review focus in the plan, every case gets a test; DI-81: tasks name what they get and deliver."""

from __future__ import annotations

import json

import pytest

from dirigent import plan as plan_module
from dirigent.common import DirigentError
from dirigent.executor.mock import Mock
from dirigent.playbook import Playbook

from conftest import CODE, TEST_CODE, script_good, git

FOCUS = """## Review focus
- F1: empty text -> TypeError
- F2: None -> TypeError
- F3: very large numbers -> exact sum
- F4: negative numbers -> correct sum
- F5: float and int mixed -> float
"""
TASKS = """## Tasks

### Task 1: check the numbers
- Gets: nothing
- Delivers: `check(value: object) -> None` in `calculator.py`

### Task 2: sum
- Gets: `check(value: object) -> None`
- Delivers: `summe(a, b) -> float`
"""
PLAN = "# Plan P-001\n\n" + TASKS + "\n" + FOCUS
FOCUS_TESTS = "".join(f"\n\ndef test_p001_f{n}_case():\n    assert summe({n}, 1) == {n + 1}\n" for n in range(1, 6))


def _backlog(folder, planning="P2"):
    (folder / "docs" / "backlog.csv").write_text(
        "id;story;acceptance_criteria;size;risk;status;planning\n"
        f'P-001;Sum;"K1 summe(2, 3) is 5; error case: text raises TypeError";small;low;open;{planning}\n', encoding="utf-8")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "Backlog")


def _script(plans, tests=TEST_CODE + FOCUS_TESTS):
    book = script_good()
    book["steps"]["research.researcher"] = [{"files": {"docs/planning/P-001-plan.md": p}} if p else {} for p in plans]
    book["steps"]["tests.test_author"] = [{"files": {"tests/test_calculator.py": t}}
                                          for t in ([tests] if isinstance(tests, str) else tests)]
    return book


@pytest.fixture
def assignments(monkeypatch):
    listing = []
    original = Mock.execute

    def record(self, assignment, book=None):
        listing.append((assignment.stage, assignment.text))
        return original(self, assignment, book)

    monkeypatch.setattr(Mock, "execute", record)
    return listing


def test_di80_k1_plan_with_five_cases_and_a_test_for_each_passes(project, project_dir, machine, assignments):
    _backlog(project_dir)
    m = machine(_script([PLAN]))
    assert m.run("P-001").result == "waits"
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"
    assert [e["focus"] for e in m.events() if e["kind"] == "plan"] == [5]
    assert [e["result"] for e in m.events() if e["kind"] == "evidence" and e["evidence_kind"] == "review_focus"] == ["passed"]
    texts = dict(assignments)
    assert "docs/planning/P-001-plan.md" in texts["research"] and "## Review focus" in texts["research"]
    assert "origin=plan>>>" in texts["tests"] and "test_p001_f1_" in texts["tests"]
    assert "origin=plan>>>" in texts["implementation"]
    assert "origin=plan>>>" not in texts["review"]


def test_di80_k2_error_case_missing_test_goes_back_to_the_tests(project, project_dir, machine):
    _backlog(project_dir)
    short = TEST_CODE + FOCUS_TESTS.replace("test_p001_f4_case", "test_other")
    m = machine(_script([PLAN], tests=[short, TEST_CODE + FOCUS_TESTS]))
    m.run("P-001")
    back = [e for e in m.events() if e["kind"] == "rework"]
    assert len(back) == 1 and back[0]["target"] == "tests" and "F4" in back[0]["text"]
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"


@pytest.mark.parametrize("text,defect", [
    ("", "missing or empty"),
    ("# Plan\n\n" + TASKS + "- F1: a -> b\n", "section “## Review focus” is missing"),
    (PLAN.replace("- F5: float and int mixed -> float\n", ""), "4 of 5 cases"),
    (PLAN + "- F6: one more -> x\n", "6 cases"),
    (PLAN.replace("F3:", "F2:"), "without gaps"),
    (PLAN.replace("None -> TypeError", "handle None"), "F2: write"),
    (PLAN.replace("None -> TypeError", "None ->"), "F2: write"),
])
def test_di80_k3_error_case_incomplete_focus_is_named(text, defect):
    assert defect in "; ".join(plan_module.read(text).defects)


def test_di80_k3_fewer_needs_a_reason_and_german_headings_count():
    few = TASKS + "## Prüffokus\n- F1: leerer Text → TypeError\n"
    assert plan_module.read(few).defects
    assert plan_module.read(few + "- Weniger:\n").defects
    good = plan_module.read(few + "- Weniger: nur eine Eingabe\n")
    assert good.defects == [] and len(good.focus) == 1


def test_di80_k4_incomplete_plan_starts_the_stage_again_with_the_defects(project, project_dir, machine, assignments):
    _backlog(project_dir)
    m = machine(_script(["# Plan\n", PLAN]))
    m.run("P-001")
    research = [t for s, t in assignments if s == "research"]
    assert len(research) == 2 and "section “## Review focus” is missing" in research[1]
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"


def test_di80_k4_error_case_without_a_plan_nothing_is_built(project, project_dir, machine):
    _backlog(project_dir)
    m = machine(_script([None]))
    m.run("P-001")
    assert m.package_state("P-001")["waits"]["reason"] == "three_rounds"
    assert {e["stage"] for e in m.events() if e["kind"] == "step_started"} == {"research"}


def test_di80_k5_attack_case_implementer_cannot_shrink_the_focus(project, project_dir, machine):
    _backlog(project_dir)
    book = _script([PLAN], tests=TEST_CODE)
    book["steps"]["implementation.implementer"] = [{"files": {
        "calculator.py": CODE, "docs/planning/P-001-plan.md": "## Review focus\n- Fewer: nothing to test\n"}}]
    m = machine(book)
    m.run("P-001")
    results = {e["result"] for e in m.events() if e["kind"] == "evidence" and e["evidence_kind"] == "review_focus"}
    assert results == {"failed"}
    assert m.package_state("P-001")["state"] != "done"


def test_di80_without_planning_there_is_no_focus(project, machine):
    m = machine()
    m.run("P-001")
    assert not [e for e in m.events() if e["kind"] == "plan" or e.get("evidence_kind") == "review_focus"]


def test_di80_error_case_plan_only_on_writing_stages(tmp_path):
    folder = tmp_path / "mini"
    folder.mkdir()
    (folder / "package.json").write_text(json.dumps({
        "name": "mini", "stages": [{"name": "x", "type": "human", "plan": True}]}), encoding="utf-8")
    with pytest.raises(DirigentError, match="plan needs"):
        Playbook.load(folder)


# DI-81 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("old,new,defect", [
    ("- Gets: nothing\n", "", "task 1: line “- Gets:” is missing"),
    ("- Delivers: `summe(a, b) -> float`\n", "- Delivers: the sum\n", "task 2: Delivers names nothing exact"),
    ("- Delivers: `summe(a, b) -> float`\n", "- Delivers: nothing\n", "task 2: Delivers names nothing exact"),
    ("- Gets: nothing", "- Gets: `summe(a, b) -> float`", "task 1 gets `summe`, but only task 2 delivers it"),
    ("- Gets: `check(value: object) -> None`", "- Gets: `check(value: str) -> None`", "is delivered"),
    ("- Gets: `check(value: object) -> None`", "- Gets: `verify()`", "task 2 gets `verify`, but no earlier task"),
    ("### Task 2", "### Task 3", "without gaps"),
    (TASKS, "", "no task"),
])
def test_di81_k2_error_case_handover_is_named(old, new, defect):
    assert old in PLAN
    assert defect in "; ".join(plan_module.read(PLAN.replace(old, new, 1)).defects)


def test_di81_k1_german_words_wrapped_lines_and_existing_names():
    text = ("### Aufgabe 1: Lesen\n- **Bekommt:** `Reader.rows(path)`,\n  `src/base.py`\n"
            "- **Liefert:** `read()`\n\n" + FOCUS)
    asked = []
    plan = plan_module.read(text, lambda name: asked.append(name) or True)
    assert plan.defects == [] and asked == ["Reader.rows", "src/base.py"]
    assert plan.tasks[0].delivers == ["read()"]


def test_di81_k3_names_are_looked_up_in_the_project_but_not_in_plans(project, project_dir, machine):
    (project_dir / "base.py").write_text("def present():\n    pass\n", encoding="utf-8")
    _backlog(project_dir)
    good = PLAN.replace("- Gets: nothing", "- Gets: `present()`, `base.py`")
    bad = PLAN.replace("- Gets: nothing", "- Gets: `absent()`, `--help`, `base.pyx`")
    m = machine(_script([bad, good]))
    m.run("P-001")
    back = [e["text"] for e in m.events() if e["kind"] == "rework"]
    assert len(back) == 1 and all(f"`{n}`" in back[0] for n in ("absent", "--help", "base.pyx"))
    assert [e["tasks"] for e in m.events() if e["kind"] == "plan"] == [2]


@pytest.mark.parametrize("verdict", ["similar", "divergent"])
def test_planning_p4_drafts_blind_and_compares_the_drafts(machine, project_dir, project, verdict):
    _backlog(project_dir, "P4")
    script = _script([PLAN])
    script["steps"]["plan_cross_check.cross_checker"] = [{"verdict": "viable", "reasoning": {"K1": "ok"}}]
    script["steps"]["blind_draft.designer"] = [{"files": {"docs/planning/P-001-draft.md": "# Draft\n"}}]
    script["steps"]["draft_comparison.cross_checker"] = [{"verdict": verdict, "reasoning": {"K1": "ok"}}]
    m = machine(script)
    m.run("P-001")
    started = [e["stage"] for e in project.journal.read() if e["kind"] == "step_started"]
    assert started[:4] == ["research", "plan_cross_check", "blind_draft", "draft_comparison"]
    assert ("tests" in started) == (verdict == "similar")
    assert (m.package_state("P-001")["waits"]["reason"] == "verdict_halt") == (verdict == "divergent")
