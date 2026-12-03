"""State as a fold, resumption without a double start (DI-14).

Property test: random aborts against the mock, before the work, in the middle
of the work, right before and right after a journal entry. No step
starts twice and none runs without a journal entry.
"""

import json
import random
from collections import Counter

import pytest

from conftest import script_good, machine_for

from dirigent.executor.mock import Crash, Mock
from dirigent.common import json_read
from dirigent.journal import Journal
from dirigent.state import fold


@pytest.mark.parametrize("sowing", range(12))
def test_random_aborts(sowing, project, tmp_path, monkeypatch):
    chance = random.Random(sowing)
    calls = tmp_path / "calls.jsonl"
    script = script_good(calls)

    real_execute = Mock.execute

    def execute(self, assignment, book=None):
        throw = chance.random()
        if throw < 0.08:
            # log the call like a real start, then die before the work
            self._call_number(f"{assignment.stage}.{assignment.role}", assignment)
            raise Crash("before the work")
        result = real_execute(self, assignment, book)
        if throw > 0.94:
            raise Crash("after the work, before the result")
        return result

    real_several = Journal.several

    def several(self, entries, before_write=None):
        entries = list(entries)
        if chance.random() < 0.03 and entries[0][0] != "approval":
            raise Crash("before the entry")
        new = real_several(self, entries, before_write)
        if chance.random() < 0.03 and entries[0][0] != "approval":
            raise Crash("after the entry")
        return new

    monkeypatch.setattr(Mock, "execute", execute)
    monkeypatch.setattr(Journal, "several", several)

    end = None
    for _ in range(80):
        m = machine_for(project, script, preflight=False)
        try:
            result = m.run("P-001")
        except Crash:
            continue
        ps = m.package_state("P-001")
        reason = (ps.get("waits") or {}).get("reason")
        if reason == "acceptance_confirm":
            end = result
            break
        if reason in ("may_have_run", "discarded", "external_effect", "executor"):
            try:
                m.approve("P-001", "repeat")
            except Crash:
                pass
            continue
        if result.result in ("obstacle", "running_already"):
            continue
    monkeypatch.setattr(Journal, "several", real_several)
    assert end is not None, "package did not reach the confirmation"

    events = project.journal.read()
    started = [e["step"] for e in events if e["kind"] == "step_started"]
    assert len(started) == len(set(started)), "a step started twice"
    called = [json.loads(z)["step"] for z in calls.read_text().splitlines() if z.strip()]
    assert all(n == 1 for n in Counter(called).values()), "an executor ran twice for the same step"
    assert set(called) <= set(started), "an executor ran without a journal entry"
    # after closing all steps are accounted for
    assert not m.package_state("P-001")["open_steps"]
    # the state file matches the fold
    m.project.state_write()
    assert json_read(project.state_file) == fold(events)


def test_state_arises_only_off_the_journal(machine, project):
    m = machine()
    m.run("P-001")
    project.state_file.write_text('{"gefaelscht": true}')
    # the file is only a copy: the Dirigent never reads it as a source
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"
    m.approve("P-001")
    assert json_read(project.state_file) == fold(project.journal.read())


def test_step_with_external_effect_becomes_never_automatic_repeated(machine, project):
    m = machine()
    m.e("step_started", step="X:P-001:pull_request", run="X", package="P-001", stage="pull_request",
        role="dirigent", executor="dirigent", external_effect=True)
    result = m.run("P-001")
    assert m.package_state("P-001")["waits"]["reason"] == "external_effect"
    assert result.result == "waits"
