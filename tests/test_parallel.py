"""Review roles run at the same time; journal and analysis stay in order."""

from __future__ import annotations

import threading
import time

from conftest import script_good

from dirigent.executor import Mock, Directory
from dirigent.machine import Machine, Options
from dirigent.project import Project


def _review_steps(project):
    return [e for e in project.journal.read() if e["kind"] == "step_started" and e["stage"] == "review"]


class CountingMock(Mock):
    """Remembers how many review assignments ran at the same time at most."""

    def __init__(self, script):
        super().__init__(script)
        self.lock = threading.Lock()
        self.now = 0
        self.at_most = 0

    def execute(self, assignment, book=None):
        if assignment.stage != "review":
            return super().execute(assignment, book)
        with self.lock:
            self.now += 1
            self.at_most = max(self.at_most, self.now)
        try:
            time.sleep(0.5)
            return super().execute(assignment, book)
        finally:
            with self.lock:
                self.now -= 1


def test_review_roles_run_concurrent(project):
    mock = CountingMock(script_good())
    m = Machine(Project.load(project.name), directory=Directory({"mock": mock}), options=Options())
    result = m.run("P-001")
    assert result.result == "waits", result
    assert mock.at_most == 2
    steps = _review_steps(project)
    assert len(steps) == 2 and all(":v0:" in s["step"] for s in steps)
    finished = {e["step"] for e in project.journal.read() if e["kind"] == "step_finished"}
    assert all(s["step"] in finished for s in steps)
    assert any(e["kind"] == "notice" and "at the same time" in e.get("text", "") for e in project.journal.read())


def test_failed_first_attempt_running_sequential_next(machine, project):
    script = script_good()
    script["steps"]["review.guardrails"] = [{"note": "kein Urteil"}, {"verdict": "passed", "findings": []}]
    m = machine(script)
    assert m.run("P-001").result == "waits"
    steps = [s["step"] for s in _review_steps(project) if s["role"] == "guardrails"]
    assert len(steps) == 2 and ":v0:" in steps[0] and ":v1:" in steps[1]
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"


def test_envelope_limited_concurrent_roles(machine):
    m = machine()
    review = next(s for s in m.flow.stages if s.name == "review")
    assert m._parallel_limit(review) == 3
    m.options.unattended = True
    m._envelope = {"parallel": 1}
    assert m._parallel_limit(review) == 1
    acceptance = next(s for s in m.flow.stages if s.name == "acceptance")
    assert m._parallel_limit(acceptance) == 1
