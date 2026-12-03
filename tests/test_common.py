import json

import pytest

from dirigent.backlog import intake_gate, read
from dirigent.common import DirigentError, fits
from dirigent.project import check_command_read
from dirigent.journal import Journal, JournalError
from dirigent.state import display, fold


def test_path_patterns():
    assert fits("tests/test_a.py", "tests/**")
    assert fits("a/b/test_x.py", "**/test_*.py")
    assert fits("test_x.py", "**/test_*.py")
    assert not fits("src/a.py", "tests/**")
    assert fits("docs/flow/state.json", "docs/flow/")
    assert fits("something/deep/x", "**")


def test_journal_chain_detects_change(tmp_path):
    p = Journal(tmp_path / "p.jsonl")
    p.append("notice", text="one")
    p.append("notice", text="two")
    assert [e["no"] for e in p.read()] == [1, 2]
    lines = (tmp_path / "p.jsonl").read_text().splitlines()
    data = json.loads(lines[0]); data["text"] = "gefälscht"
    (tmp_path / "p.jsonl").write_text(json.dumps(data) + "\n" + lines[1] + "\n")
    with pytest.raises(JournalError):
        p.read()


def test_journal_unknown_kind(tmp_path):
    with pytest.raises(DirigentError):
        Journal(tmp_path / "p.jsonl").append("exists_not")


@pytest.mark.parametrize("command", ["pytest || true", "pytest | tee x", "pytest; rm -rf /", "-rf", "pytest && echo",
                                    ["pytest", "||", "true"], ["-x"], ["sh", "-c", "a|b"], "$(boese)"])
def test_check_command_rejected(command):
    with pytest.raises(DirigentError):
        check_command_read(command)


def test_check_command_allowed():
    assert check_command_read("python -m pytest -q") == ["python", "-m", "pytest", "-q"]
    assert check_command_read(["C:\\Python\\python.exe", "-m", "pytest"])[0].endswith("python.exe")


def test_backlog_of_repositories_is_readable():
    from pathlib import Path

    packages = read(Path(__file__).parent.parent / "docs" / "backlog.csv")
    assert len(packages) >= 42  # grows with the backlog
    assert packages[0].id == "DI-01"
    assert all(p.criteria for p in packages)


def test_intake_gate():
    from dirigent.backlog import from_row

    rules = {"key_id": r"[A-Z]+-\d+", "must_contain": ["error case|Fehlerfall"]}
    assert intake_gate(from_row({"id": "P-1", "story": "x", "acceptance_criteria": "K1; Fehlerfall: y"}), rules) == []
    assert intake_gate(from_row({"id": "P-1", "story": "x", "acceptance_criteria": "K1"}), rules)
    assert intake_gate(from_row({"id": "broken", "story": "", "acceptance_criteria": ""}), rules)


def test_waiting_and_in_check_close_self_off():
    events = [
        {"kind": "step_started", "package": "P", "step": "s1", "stage": "review", "time": "2026-01-01T00:00:00Z", "hash": "a"},
        {"kind": "hold", "package": "P", "reason": "stop", "time": "2026-01-01T00:01:00Z", "hash": "b"},
    ]
    ps = fold(events)["packages"]["P"]
    assert display(ps, {"review": "verdict"}) == "waits for you"
    ps["waits"] = None
    assert display(ps, {"review": "verdict"}) == "in review"
