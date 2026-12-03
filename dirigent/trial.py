"""Trial run without keys and without cost (DI-58).

``dirigent trial`` creates a small sample project with Git, backlog,
project file and catalog and runs a package against the mock:
tests first, implementation, evidence gate with a real check command, review, acceptance,
up to the hold where you confirm. Everything lives in its own folder,
including the Dirigent's folder (``DIRIGENT_HOME``), so that nothing gets into your
registered projects. The check command is ``python -m unittest``, so
no extra packages are needed.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from .common import DirigentError, json_write, text_write

PROJECT = "trial"

CODE = '''def add(a, b):
    """Sum of two numbers; text instead of a number is an error."""
    if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        raise TypeError("numbers expected")
    return a + b
'''

TESTS = '''import unittest

from calculator import add


class TestAdd(unittest.TestCase):
    def test_p001_k1_add(self):
        self.assertEqual(add(2, 3), 5)

    def test_p001_k2_error_case(self):
        with self.assertRaises(TypeError):
            add("a", 1)


if __name__ == "__main__":
    unittest.main()
'''

BACKLOG = (
    "id;story;acceptance_criteria;size;risk;target;depends;status\n"
    'P-001;Sum of two numbers;"add(2, 3) returns 5; error case: text instead of a number raises TypeError";small;low;yes;;open\n'
)

PRICES = {"input": 1, "output": 2, "per": 1000, "unit": "USD"}
CATALOG = {
    "version": "1",
    "price_date": "2026-12-01",
    "base_values": {"*": "standard", "acceptance": "strong"},
    "executor": {"mock": {"environment": []}},
    "entries": [
        {"name": "trial-standard", "tier": "standard", "executor": "mock", "model": "trial-model-a",
         "provider": "mock", "prices": PRICES, "projects": ["*"], "private_allowed": True, "comparison": "trial"},
        {"name": "trial-cheap", "tier": "cheap", "executor": "mock", "model": "trial-model-a",
         "provider": "mock", "prices": PRICES, "projects": ["*"], "private_allowed": True, "comparison": "trial"},
        {"name": "trial-strong", "tier": "strong", "executor": "mock", "model": "trial-model-b",
         "provider": "mock", "prices": PRICES, "projects": ["*"], "private_allowed": True, "comparison": "trial"},
    ],
}


def script() -> dict[str, Any]:
    return {
        "cost": 0.01,
        "steps": {
            "tests.test_author": [{"files": {"tests/test_calculator.py": TESTS},
                                 "note": "Tests for K1 and K2 written, both name P-001.\n"}],
            "implementation.implementer": [{"files": {"calculator.py": CODE},
                                    "note": "Implemented.\n\n## Shortcuts\n- none\n"}],
            "review": [{"verdict": "passed", "findings": []}],
            "acceptance.reality-checker": [{"verdict": "accepted",
                                         "reasoning": {"K1": "test_p001_k1_add green",
                                                         "K2": "test_p001_k2_error_case green"}}],
        },
    }


def create(folder: Path) -> tuple[Path, Path, Path]:
    """Creates the sample project, the Dirigent's folder and the script; returns the three paths."""
    from .gitops import git

    project = folder / "project"
    home = folder / "home"
    if project.exists() and any(project.iterdir()):
        raise DirigentError(f"{project} is not empty; trial needs a new folder")
    project.mkdir(parents=True, exist_ok=True)
    home.mkdir(parents=True, exist_ok=True)
    text_write(project / "README.md", "# Trial\n\nSample project for dirigent trial.\n")
    text_write(project / "tests" / "__init__.py", "")
    text_write(project / "tests" / "test_start.py",
                   "import unittest\n\n\nclass TestStart(unittest.TestCase):\n    def test_start(self):\n"
                   "        self.assertTrue(True)\n")
    text_write(project / "docs" / "backlog.csv", BACKLOG)
    text_write(project / ".gitignore", "__pycache__/\ndocs/flow/\n.dirigent-notes/\n")
    json_write(project / "catalog.json", CATALOG)
    json_write(project / ".claude" / "workflow.json", {
        "name": PROJECT,
        "dirigent": {
            "check_command": [sys.executable, "-m", "unittest", "-q"],
            "catalog": "catalog.json",
            "pull_request": {"open": False},
            "traceability": {"required": True},
            "timeout_seconds": 120,
        },
    })
    file = folder / "script.json"
    json_write(file, script())
    git(project, "init", "-q", "-b", "main")
    git(project, "config", "user.email", "trial@example.org")
    git(project, "config", "user.name", "Trial")
    git(project, "config", "commit.gpgsign", "false")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "Sample project")
    return project, home, file


def execute(folder: Path | None = None, output=print) -> int:
    folder = Path(folder or tempfile.mkdtemp(prefix="dirigent-trial-")).resolve()
    project_path, home, file = create(folder)
    old = {k: os.environ.get(k) for k in ("DIRIGENT_HOME", "DIRIGENT_MOCK")}
    os.environ["DIRIGENT_HOME"] = str(home)
    os.environ["DIRIGENT_MOCK"] = str(file)
    try:
        from .machine import Machine
        from .project import Project, register

        register(PROJECT, project_path, {"run": 1.0, "month": 5.0, "unit": "USD"})
        machine = Machine(Project.load(PROJECT))
        output(f"Sample project: {project_path}")
        output("Run for P-001 against the mock (no model, no cost) …\n")
        result = machine.run("P-001")
        for e in machine.events():
            if e["kind"] == "step_finished" and e.get("status"):
                output(f"  {e['stage']:<14} {e.get('role') or '':<18} {e['status']}")
            elif e["kind"] == "evidence":
                output(f"  {'evidence':<14} {e.get('evidence_kind', ''):<18} {e.get('result')}")
            elif e["kind"] == "hold":
                output(f"  {'hold':<14} {e.get('reason', ''):<18} {e.get('needs', '')}")
        output(f"\nResult: {result}")
        handoff = project_path / "docs" / "handoff" / "CURRENT.md"
        if handoff.exists():
            output(f"Handoff: {handoff}")
        separator = "set" if os.name == "nt" else "export"
        output("\nContinue by hand (in this shell):")
        output(f"  {separator} DIRIGENT_HOME={home}")
        output(f"  {separator} DIRIGENT_MOCK={file}")
        output(f"  dirigent status {PROJECT}")
        output(f"  dirigent options {PROJECT}")
        output(f"  dirigent approve {PROJECT} P-001")
        output(f"  dirigent run {PROJECT} P-001")
        return 0 if result.result in ("completed", "waits") else 2
    finally:
        for keys, value in old.items():
            if value is None:
                os.environ.pop(keys, None)
            else:
                os.environ[keys] = value

