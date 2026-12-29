"""DI-82: the same command with the same error for the third time halts and reports."""

from __future__ import annotations

import json
import sys
import time

import pytest

from dirigent import loopguard
from dirigent.executor.agents import ClaudeCode, Codex, OpenCode
from dirigent.executor.contract import Assignment, process_execute

from conftest import CODE, script_good

TEST = "python -m pytest -q"
ERROR = "E  assert 4 == 5\n1 failed in 0.12s"


def _configure(folder, **values):
    file = folder / "dirigent.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    data.update(values)
    file.write_text(json.dumps(data), encoding="utf-8")


def _implementation(m, status=None):
    return [e for e in m.events() if e["kind"] == "step_finished" and e.get("stage") == "implementation"
            and status in (None, e["status"])]


# What counts as the same ---------------------------------------------------------------


def _pairs(*calls):
    return [loopguard.pair(c, e) for c, e in calls]


def test_di82_k1_third_time_the_same_counts_not_the_second():
    same = [(TEST, ERROR), ("python  -m pytest\n-q", ERROR.replace("0.12s", "3.4s"))]
    assert not loopguard.reached(_pairs(*same), 3)
    assert loopguard.reached(_pairs(*same, ("ls", None), (TEST, ERROR)), 3)


@pytest.mark.parametrize("third", [
    (TEST, "E  assert 3 == 5\n1 failed in 0.12s"),  # another value: something moved
    ("python -m pytest -q tests/test_a.py", ERROR),  # another command
    (TEST, None),  # succeeded
])
def test_di82_k2_error_case_progress_is_no_loop(third):
    assert not loopguard.reached(_pairs((TEST, ERROR), (TEST, ERROR), third), 3)


def test_di82_k2_success_in_between_starts_again_and_empty_errors_do_not_count():
    assert not loopguard.reached(_pairs((TEST, ERROR), (TEST, ERROR), (TEST, None), (TEST, ERROR)), 3)
    assert not loopguard.reached(_pairs(*[("grep -q x y", "Exit code 1")] * 5), 3)


def test_di82_fleeting_parts_do_not_hide_a_loop():
    a = "2026-12-29T10:00:01Z /tmp/pytest-1/x: <obj at 0x7f01> failed in 1.2s"
    b = "2026-12-29T10:07:44Z /tmp/pytest-2/x: <obj at 0x7fff> failed in 11.02s"
    assert loopguard.error_key(a) == loopguard.error_key(b)


# Reading the agent programs ----------------------------------------------------------------


def _claude(n, error, output=ERROR):
    return [{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": f"t{n}", "name": "Bash",
                                                           "input": {"command": TEST}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": f"t{n}", "is_error": error,
                                                      "content": [{"type": "text", "text": output}]}]}}]


def _codex(n, error, output=ERROR):
    return [{"type": "item.completed", "item": {"id": f"i{n}", "type": "command_execution", "command": TEST,
                                                "aggregated_output": output, "exit_code": 1 if error else 0}}]


def _opencode(n, error, output=ERROR):
    return [{"type": "tool_use", "part": {"tool": "bash", "state": {
        "status": "completed", "input": {"command": TEST}, "output": output, "metadata": {"exit": 1 if error else 0}}}}]


ADAPTERS = [(ClaudeCode, _claude), (Codex, _codex), (OpenCode, _opencode)]


@pytest.mark.parametrize("adapter,events", ADAPTERS)
def test_di82_k3_all_agent_programs_are_read(adapter, events):
    watch = loopguard.Watch(3, None, adapter().calls)
    seen = [watch.line(json.dumps(e)) for n in range(3) for e in events(n, True)]
    assert seen[-1] and not any(seen[:-1])
    assert TEST in watch.text and "1 failed" in watch.text
    watch = loopguard.Watch(3, None, adapter().calls)
    assert not any(watch.line(json.dumps(e)) for n in range(4) for e in events(n, n != 2))


@pytest.mark.parametrize("line", ["", "no json", "{broken", "[]", '{"type": "user", "message": null}',
                                  '{"type": "item.completed", "item": {"type": "command_execution"}}',
                                  '{"type": "tool_use", "part": {"tool": "bash", "state": []}}', '{"type": "user", "message": 3}'])
def test_di82_error_case_unreadable_lines_never_crash(line):
    for adapter, _ in ADAPTERS:
        assert loopguard.Watch(3, None, adapter().calls).line(line) is False


def _assignment(folder, **more):
    return Assignment(step="s", project="p", package="P-1", stage="implementation", role="implementer", text="x" * 200_000,
                      workdir=folder, note_path=folder / "note.md", write_area=["**"], tier="standard", timeout=60,
                      environment={}, **more)


@pytest.mark.parametrize("adapter,events", ADAPTERS)
def test_di82_k3_running_program_is_ended_at_the_third_time(tmp_path, monkeypatch, adapter, events):
    # The program never reads its input and would run for another minute.
    lines = [json.dumps(e) for n in range(3) for e in events(n, True)]
    script = tmp_path / "agent.py"
    script.write_text(f"import time\nfor line in {lines!r}:\n    print(line, flush=True)\ntime.sleep(60)\n", encoding="utf-8")
    monkeypatch.setattr(adapter, "command", lambda self, a: ([sys.executable, str(script)], a.text))
    begin = time.monotonic()
    result = adapter().execute(_assignment(tmp_path, loop_limit=3))
    assert time.monotonic() - begin < 30
    assert result.status == "loop" and "3 times" in result.reason and len(result.calls) == 3


def test_di82_watched_run_reads_input_error_output_and_keeps_the_timeout(tmp_path):
    import os

    # Bytes, because Python on Windows reads the input in the code page of the system.
    code = "import sys; t = sys.stdin.buffer.read().decode('utf-8'); print(len(t)); print('bad', file=sys.stderr); sys.exit(4)"
    run = process_execute([sys.executable, "-c", code], tmp_path, dict(os.environ), 60, input_="ä" * 300_000, watch=lambda z: False)
    assert (run.code, run.output.strip(), run.error.strip(), run.aborted) == (4, "300000", "bad", None)
    begin = time.monotonic()
    run = process_execute([sys.executable, "-c", "import time; print('a', flush=True); time.sleep(60)"], tmp_path,
                          dict(os.environ), 1, watch=lambda z: False)
    assert run.aborted == "timeout" and run.output.strip() == "a" and time.monotonic() - begin < 30


# In the flow ------------------------------------------------------------------------------


def test_di82_k3_step_with_a_loop_halts_without_another_attempt(project, machine):
    book = script_good()
    book["steps"]["implementation.implementer"] = [{"calls": [[TEST + " --key sk-" + "a1" * 12, ERROR]] * 3,
                                                    "files": {"calculator.py": CODE}}]
    m = machine(book)
    assert m.run("P-001").result == "waits"
    waits = m.package_state("P-001")["waits"]
    assert waits["reason"] == "loop" and "implementation/implementer" in waits["text"]
    assert len(_implementation(m)) == 1 and _implementation(m)[0]["status"] == "loop"
    # only fingerprints and redacted text in the journal
    text = project.journal.path.read_text(encoding="utf-8")
    assert "a1a1a1a1a1a1" not in text


def test_di82_k4_counts_over_steps_until_you_approve(project, machine):
    book = script_good()
    fail = {"calls": [[TEST, ERROR]] * 2, "status": "error", "reason": "gave up"}
    book["steps"]["implementation.implementer"] = [fail, fail, {"calls": [[TEST, ERROR], [TEST, None]],
                                                                "files": {"calculator.py": CODE}}]
    m = machine(book)
    m.run("P-001")
    assert [e["status"] for e in _implementation(m)] == ["error", "loop"]
    assert m.package_state("P-001")["waits"]["reason"] == "loop"
    m.approve("P-001")
    m.run("P-001")
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"


def test_di82_k5_same_red_check_command_halts_at_the_third_time(project, machine):
    book = script_good()
    book["steps"]["implementation.implementer"] = [
        {"files": {"calculator.py": f"# round {n}\ndef summe(a, b):\n    return 0\n"}} for n in range(5)]
    m = machine(book)
    m.run("P-001")
    red = [e for e in m.events() if e["kind"] == "evidence" and e["evidence_kind"] == "check_command"]
    assert len(red) == 3 and m.package_state("P-001")["waits"]["reason"] == "loop"
    assert len([e for e in m.events() if e["kind"] == "rework"]) == 2


def test_di82_k5_other_error_each_round_stays_with_the_three_rounds(project, machine):
    book = script_good()
    book["steps"]["implementation.implementer"] = [
        {"files": {"calculator.py": f"def summe(a, b):\n    return {n}0\n"}} for n in range(1, 6)]
    m = machine(book)
    m.run("P-001")
    assert m.package_state("P-001")["waits"]["reason"] == "three_rounds"


def test_di82_switch_and_invalid_values(project, project_dir, machine):
    assert [loopguard.count({"loop_guard": v}) for v in (False, {"off": True}, {"count": 5}, {"count": 0}, {"count": "x"}, {}, None)] \
        == [0, 0, 5, 3, 3, 3, 3]
    _configure(project_dir, loop_guard={"off": True})
    book = script_good()
    book["steps"]["implementation.implementer"] = [{"calls": [[TEST, ERROR]] * 9, "files": {"calculator.py": CODE}}]
    m = machine(book)
    m.run("P-001")
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"
