"""Creating the project file: ``dirigent init`` (DI-59).

Writes a commented ``.claude/workflow.json`` with a section
``"dirigent"``. If the file already exists (say from the Claude Code plugin), only
the section is added when it is missing; existing values stay untouched.
Keys starting with ``_`` are notes and are skipped everywhere.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import DirigentError, json_read, json_write


def check_command_guess(path: Path) -> list[str] | None:
    if (path / "pyproject.toml").exists() or (path / "pytest.ini").exists() or (path / "tests").is_dir():
        return ["python", "-m", "pytest", "-q"]
    if (path / "package.json").exists():
        return ["npm", "test"]
    if (path / "go.mod").exists():
        return ["go", "test", "./..."]
    if (path / "Cargo.toml").exists():
        return ["cargo", "test"]
    return None


def section(path: Path) -> dict[str, Any]:
    command = check_command_guess(path)
    values = {
        "_notice": "The Dirigent's own values; they take precedence over the general ones. Check with: dirigent options <project>",
        "playbook": "software",
        "_notice_playbook": "software, game, documentation, business_idea or a folder of your own",
        "check_command": command,
        "_notice_check_command": "list without a shell, as in CI; the evidence gate runs it"
        + ("" if command else ". Not detected: please enter it as check_command, otherwise the preflight check halts."),
        "backlog": "docs/backlog.csv",
        "strictness": "light",
        "_notice_strictness": "light, standard or full; per stage under phases.<stage>.strictness",
        "phases": {"_notice": "Switch a stage off with false, e.g. \"research\": false. Required are evidence, acceptance and your holds."},
        "roles": {"_notice": "Switch a role off or on, e.g. \"quality\": false or \"accessibility\": true (also privacy, interfaces)"},
        "capabilities": {"_notice": "\"net\": false takes the web tools away from roles like the researcher"},
        "lessons": {"count": 3, "_notice": "up to this many confirmed lessons per assignment; \"off\": true switches off"},
        "knowledge": {"_notice": "optionally \"command\": [program, arguments]; gets the keywords of the package, the output goes into the assignment as data"},
        "handoff": {"off": False},
        "traceability": {"required": False, "_notice": "true: every criterion K1..Kn needs a test that names the package id and the criterion"},
        "pull_request": {"open": True},
    }
    if command is None:
        values.pop("check_command")
    return values


def create(path: Path) -> tuple[Path, str]:
    path = Path(path).resolve()
    if not path.is_dir():
        raise DirigentError(f"{path} is not a folder")
    file = path / ".claude" / "workflow.json"
    if file.exists():
        data = json_read(file)
        if not isinstance(data, dict):
            raise DirigentError(f"{file} is not a JSON object; please check by hand")
        if isinstance(data.get("dirigent"), dict):
            return file, "unchanged: the dirigent section already exists"
        data["dirigent"] = section(path)
        json_write(file, data)
        return file, "dirigent section added, other values unchanged"
    json_write(file, {"name": path.name, "dirigent": section(path)})
    return file, "created"
