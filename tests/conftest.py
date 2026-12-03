"""Shared helpers: a throwaway project with Git, backlog and mock.

No agent program and no key needed (DI-09). The sample backlog and some notes keep
their German column names and words on purpose: they exercise the old names (DI-79).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from dirigent import common
from dirigent.executor import Mock, Directory
from dirigent.catalog import Catalog
from dirigent.machine import Machine, Options
from dirigent.project import Project, register

TEST_CODE = """from calculator import summe


def test_k1_summe():
    assert summe(2, 3) == 5


def test_fehlerfall_text():
    import pytest
    with pytest.raises(TypeError):
        summe("a", 1)
"""

CODE = """def summe(a, b):
    if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        raise TypeError("Zahlen erwartet")
    return a + b
"""

BACKLOG = (
    "id;story;akzeptanzkriterien;groesse;risiko;ziel;abhaengig;status\n"
    'P-001;Summe zweier Zahlen;"K1 summe(2, 3) ergibt 5; Fehlerfall: Text statt Zahl löst TypeError aus";klein;niedrig;ja;;offen\n'
    'P-002;Differenz;"K1 differenz(5, 3) ergibt 2; Fehlerfall: Text löst TypeError aus";mittel;hoch;nein;P-001;offen\n'
    'P-003;Ohne Fehlerfall;"K1 irgendwas";;;;;offen\n'
)

CATALOG = {
    "version": "1",
    "price_date": "2026-11-01",
    "base_values": {"*": "standard", "tests": "standard", "implementation": "standard", "review": "cheap", "acceptance": "strong"},
    "executor": {"mock": {"environment": []}},
    "entries": [
        {"name": "a-cheap", "tier": "cheap", "executor": "mock", "model": "model-a-small", "provider": "test",
         "prices": {"input": 1, "output": 2, "per": 1000, "unit": "USD"}, "projects": ["*"], "private_allowed": True,
         "comparison": "test"},
        {"name": "a-standard", "tier": "standard", "executor": "mock", "model": "model-a", "provider": "test",
         "prices": {"input": 2, "output": 4, "per": 1000, "unit": "USD"}, "projects": ["*"], "private_allowed": True,
         "comparison": "test"},
        {"name": "b-strong", "tier": "strong", "executor": "mock", "model": "model-b", "provider": "test",
         "prices": {"input": 5, "output": 10, "per": 1000, "unit": "USD"}, "projects": ["*"], "private_allowed": True,
         "comparison": "test"},
        {"name": "a-strong", "tier": "strong", "executor": "mock", "model": "model-a-large", "provider": "test",
         "prices": {"input": 5, "output": 10, "per": 1000, "unit": "USD"}, "projects": ["*"], "private_allowed": True,
         "comparison": "test"},
    ],
}


def script_good(calls: Path | None = None) -> dict:
    return {
        "calls": str(calls) if calls else None,
        "cost": 0.01,
        "steps": {
            "tests.test_author": [{"files": {"tests/test_calculator.py": TEST_CODE}}],
            "implementation.implementer": [{"files": {"calculator.py": CODE}, "note": "Umgesetzt.\n\n## Abkürzungen\n- keine Prüfung auf Gleitkomma-Überlauf\n"}],
            "review": [{"verdict": "passed", "findings": []}],
            "acceptance.reality-checker": [{"verdict": "accepted", "reasoning": {"K1": "Test grün", "K2": "Test grün"}}],
        },
    }


def git(folder: Path, *arguments: str) -> str:
    return subprocess.run(["git", *arguments], cwd=folder, check=True, capture_output=True, text=True).stdout


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    folder = tmp_path / "home"
    monkeypatch.setenv("DIRIGENT_HOME", str(folder))
    monkeypatch.delenv("DIRIGENT_UNATTENDED", raising=False)
    monkeypatch.delenv("DIRIGENT_MOCK", raising=False)
    common.set_clock(None)
    yield folder
    common.set_clock(None)


@pytest.fixture
def project_dir(tmp_path) -> Path:
    folder = tmp_path / "demo"
    folder.mkdir()
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.email", "test@example.org")
    git(folder, "config", "user.name", "Test")
    git(folder, "config", "commit.gpgsign", "false")
    (folder / "tests").mkdir()
    (folder / "tests" / "test_empty.py").write_text("def test_leer():\n    assert True\n", encoding="utf-8")
    (folder / "docs").mkdir()
    (folder / "docs" / "backlog.csv").write_text(BACKLOG, encoding="utf-8")
    (folder / "catalog.json").write_text(json.dumps(CATALOG), encoding="utf-8")
    (folder / "dirigent.json").write_text(json.dumps({
        "name": "demo",
        "check_command": [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        "catalog": "catalog.json",
        "strictness": "light",
        "pull_request": {"open": False},
        "timeout_seconds": 120,
    }), encoding="utf-8")
    (folder / ".gitignore").write_text("__pycache__/\n.pytest_cache/\ndocs/flow/\n", encoding="utf-8")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "Start")
    return folder


@pytest.fixture
def project(project_dir) -> Project:
    register("demo", project_dir, {"run": 5.0, "month": 50, "unit": "USD"})
    return Project.load("demo")


def machine_for(project: Project, script: dict, **options) -> Machine:
    mock = Mock(script)
    directory = Directory({"mock": mock})
    project = Project.load(project.name)
    return Machine(project, directory=directory, options=Options(**options))


@pytest.fixture
def machine(project):
    def build(script: dict | None = None, **options) -> Machine:
        return machine_for(project, script or script_good(), **options)

    return build
