"""A package runs through all stages against the mock."""

from __future__ import annotations

from dirigent import gitops
from dirigent.common import json_read
from dirigent.state import fold


def test_package_running_until_to_confirmation(machine, project):
    m = machine()
    result = m.run("P-001")
    assert result.result == "waits", result
    ps = m.package_state("P-001")
    assert ps["state"] == "done"
    assert ps["waits"]["reason"] == "acceptance_confirm"
    assert ps["last_evidence"]["result"] == "passed"
    # the state file is exactly the fold of the journal (DI-14)
    assert json_read(project.state_file) == fold(project.journal.read())
    # main branch unchanged, work in the package branch
    assert not (project.path / "calculator.py").exists()
    assert (m.workdir("P-001") / "calculator.py").exists()
    # a shortcut of the implementer becomes a backlog proposal
    kinds = [e["kind"] for e in project.journal.read()]
    assert "backlog_proposal" in kinds

    assert m.approve("P-001") == "accepted"
    result = m.run("P-001")
    assert result.result == "waits"
    assert m.package_state("P-001")["waits"]["reason"] == "merge"

    # you merge the branch
    gitops.git(project.path, "merge", "-q", "--no-ff", "-m", "Merge P-001", "dirigent/P-001")
    assert m.approve("P-001") == "merge confirmed"
    result = m.run("P-001")
    assert result.result in ("completed", "obstacle")
