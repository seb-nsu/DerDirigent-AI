"""DI-77: replay a run from the journal against the mock."""

from __future__ import annotations

import os

import pytest

from conftest import script_good

from dirigent import cli, replay
from dirigent.common import DirigentError


def _rework_book():
    book = script_good()
    book["steps"]["review"] = [{"verdict": "failed", "findings": [
        {"key_id": "B1", "kind": "error", "severity": "important", "text": "Prüfung fehlt", "proposal": "blocked"}]},
        {"verdict": "passed", "findings": []}]
    return book


def test_di77_k1_same_track(project, machine, tmp_path, home):
    m = machine(_rework_book())
    m.run("P-001")
    book = replay.script(m, "P-001")
    assert "calculator.py" in book["steps"]["implementation.implementer"][0]["files"]
    report = replay.replay(m, "P-001", tmp_path / "after")
    assert report["equal"], replay.text(report)
    assert report["original"][-1].startswith("hold") and len(report["original"]) > 8
    assert os.environ["DIRIGENT_HOME"] == str(home)  # home folder reset
    # the original stays untouched: no second run in its own journal
    assert len([e for e in m.events() if e["kind"] == "run_started"]) == 1


def test_di77_k2_error_case_deviation_becomes_shown(project, machine, tmp_path, monkeypatch, capsys):
    m = machine()
    m.run("P-001")
    real = replay.script

    def changed(machine_, package_id):
        book = real(machine_, package_id)
        book["steps"]["acceptance.reality-checker"][0]["verdict"] = "not_accepted"
        return book

    monkeypatch.setattr(replay, "script", changed)
    assert cli.main(["replay", "demo", "P-001", "--folder", str(tmp_path / "after")]) == 1
    output = capsys.readouterr().out
    assert "Deviation at entry" in output and "verdict accepted" in output and "verdict not_accepted" in output


def test_di77_k3_error_case_without_steps(project, machine):
    with pytest.raises(DirigentError, match="no step for"):
        replay.replay(machine(), "P-001")
