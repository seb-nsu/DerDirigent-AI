"""Project: project file in the repository, storage and settings outside the repository.

The project file is ``.claude/workflow.json``, the same file
Claude Code plugins for workflows read (format in ``docs/formats.md``). Keys
only the Dirigent needs differently are in its ``"dirigent"`` section there and
take precedence over the general ones, e.g. a check command as a list without a shell.
``dirigent.json`` is only read when ``.claude/workflow.json`` is missing.
Budget and approval envelope are not in the repository but in the Dirigent's
folder, so that no executor can change them (DI-07, DI-13, DI-17).
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import legacy
from . import gitops
from .common import DirigentError, home, json_read, json_write, text_write
from .journal import Journal
from .state import fold

PROJECT_FILES = [".claude/workflow.json", "dirigent.json"]
STANDARD_BUDGET_RUN = 10.0  # USD, set on 29.11.2026
STORE = "docs/flow"

# Paths no executor may change (DI-13). Extended by the locked
# paths from the project file.
OWN_PATHS = [
    "docs/flow/**",
    "dirigent.json",
    ".claude/workflow.json",
    ".dirigent/**",
]

STANDARD_SETTINGS: dict[str, Any] = {
    "playbook": "software",
    "main_branch": "main",
    "backlog": "docs/backlog.csv",
    "strictness": "light",
    "phases": {},
    "tier_choice": {
        "raise_if": {"size": "large", "risk": "high"},
        "lower_if": {"size": "small", "risk": "low"},
        "lower_allowed": ["tests", "review"],
        "escalation_after_rounds": 2,
    },
    "locked_paths": [],
    # Paths whose example keys do not count as credentials (DI-40)
    "secrets_exceptions": [],
    "metrics_minimum_count": 10,
    "forecast_minimum_count": 5,
    "loop_brake_factor": 5,
    "retro_after_packages": 5,
    "guard": {"mode": "signal"},
    "private": False,
    "timeout_seconds": 3600,
    "pull_request": {"open": True},
}

_SPECIAL_CHARS = re.compile(r"[|&;<>()$`\\\n\r*?{}\[\]~!#]")
# In the list form there is no shell; still refused is everything that
# looks like chaining, redirection or substitution.
_LISTING_FORBIDDEN = re.compile(r"[|;<>`\n\r]|&&|^&$|\$\(")


def check_command_read(value: Any) -> list[str]:
    """Check command as a fixed list of arguments, without a shell (DI-16).

    Refused are shell special characters in any argument and a leading
    hyphen in the program. ``|| true`` or a pipe are thus ruled out.
    """
    if value is None:
        raise DirigentError("No check command in the project file")
    if isinstance(value, str):
        if _SPECIAL_CHARS.search(value):
            raise DirigentError(f"check command contains shell special characters: {value!r}")
        arguments = shlex.split(value)
    elif isinstance(value, list) and all(isinstance(a, str) for a in value):
        arguments = list(value)
    else:
        raise DirigentError("check command must be a text or a list of texts")
    if not arguments:
        raise DirigentError("check command is empty")
    if arguments[0].startswith("-"):
        raise DirigentError(f"check command starts with a hyphen: {arguments[0]!r}")
    for argument in arguments:
        if _LISTING_FORBIDDEN.search(argument):
            raise DirigentError(f"check command contains shell special characters: {argument!r}")
    return arguments


# --- Directory of the projects in the Dirigent's folder -------------------------


def directory_path() -> Path:
    return home() / "projects.json"


def directory() -> dict[str, Any]:
    return json_read(directory_path(), {}) or {}


def register(name: str, path: Path, budget: dict[str, Any] | None = None) -> None:
    data = directory()
    entry = data.get(name, {})
    entry["path"] = str(Path(path).resolve())
    if budget is not None:
        entry["budget"] = budget
    elif "budget" not in entry:
        entry["budget"] = {"run": STANDARD_BUDGET_RUN, "month": None, "unit": "USD"}
    data[name] = entry
    json_write(directory_path(), data)


@dataclass
class Project:
    name: str
    path: Path
    settings: dict[str, Any]
    specs: dict[str, Any] = field(default_factory=dict)  # from the Dirigent's folder

    # Laden ---------------------------------------------------------------------

    @classmethod
    def load(cls, name_or_path: str) -> "Project":
        entries = directory()
        if name_or_path in entries:
            name = name_or_path
            path = Path(entries[name]["path"])
            specs = entries[name]
        else:
            path = Path(name_or_path).resolve()
            if not path.is_dir():
                raise DirigentError(
                    f"Project {name_or_path!r} is not registered and not a folder. "
                    "Register with: dirigent register NAME PATH"
                )
            name = None
            specs = {}
            for candidate, entry in entries.items():
                if Path(entry["path"]) == path:
                    name, specs = candidate, entry
        from .migrate import project_folder

        project_folder(path)
        settings = cls.settings_read(path)
        name = name or settings.get("name") or path.name
        return cls(name=name, path=path, settings=settings, specs=specs)

    @staticmethod
    def settings_read(path: Path, raw_data: dict[str, Any] | None = None) -> dict[str, Any]:
        if raw_data is None:
            raw_data = {}
            for file in PROJECT_FILES:
                if (path / file).exists():
                    raw_data = json_read(path / file, {}) or {}
                    break
        raw_data = legacy.translate(raw_data)
        settings = {k: (dict(v) if isinstance(v, dict) else v) for k, v in STANDARD_SETTINGS.items()}
        own = raw_data.get("dirigent")
        if isinstance(own, dict):
            raw_data = {**{k: v for k, v in raw_data.items() if k != "dirigent"}, **own}
        for keys, value in raw_data.items():
            if isinstance(value, dict) and isinstance(settings.get(keys), dict):
                settings[keys] = {**settings[keys], **value}
            else:
                settings[keys] = value
        return settings

    def settings_main_branch(self) -> dict[str, Any]:
        """Project file as it is on the main branch (DI-16)."""
        for file in PROJECT_FILES:
            text = gitops.file_in_snapshot(self.path, self.main_branch, file)
            if text is not None:
                import json

                try:
                    return self.settings_read(self.path, json.loads(text))
                except json.JSONDecodeError as error:
                    raise DirigentError(f"{file} on the main branch is not JSON") from error
        return self.settings_read(self.path, {})

    # Paths ---------------------------------------------------------------------

    @property
    def main_branch(self) -> str:
        return self.settings.get("main_branch", "main")

    @property
    def store(self) -> Path:
        return self.path / STORE

    @property
    def journal(self) -> Journal:
        return Journal(self.store / "journal.jsonl", home() / "locks" / f"{self.name}.journal")

    @property
    def state_file(self) -> Path:
        return self.store / "state.json"

    @property
    def obstacles(self) -> Path:
        return self.store / "obstacles.md"

    @property
    def home_dir(self) -> Path:
        path = home() / "projects" / self.name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def locked_paths(self, extra: list[str] | None = None) -> list[str]:
        paths = list(OWN_PATHS)
        paths += list(self.settings.get("locked_paths") or [])
        workflow = json_read(self.path / ".claude/workflow.json", {}) or {}
        paths += list(workflow.get("locked_paths") or workflow.get("locked") or [])
        backlog = self.settings.get("backlog")
        if backlog:
            paths.append(backlog)
        return paths + list(extra or [])

    # State ---------------------------------------------------------------------

    def state(self) -> dict[str, Any]:
        return fold(self.journal.read())

    def state_write(self) -> dict[str, Any]:
        state = self.state()
        json_write(self.state_file, state)
        return state

    def event(self, kind: str, **data: Any) -> dict[str, Any]:
        from .stop import imprint_preflight

        event = self.journal.several([(kind, data)], before_write=lambda so_far, new: imprint_preflight(self, so_far, new))[-1]
        self.state_write()
        return event

    # Budget --------------------------------------------------------------------

    @property
    def budget(self) -> dict[str, Any]:
        return dict(self.specs.get("budget") or {})

    def obstacles_write(self, entries: list[str]) -> None:
        if not entries:
            if self.obstacles.exists():
                text_write(self.obstacles, "# Obstacles\n\nNo open obstacles.\n")
            return
        lines = ["# Obstacles", "", "Found by the preflight check. The run starts only once they are fixed.", ""]
        lines += [f"- [ ] {entry}" for entry in entries]
        text_write(self.obstacles, "\n".join(lines) + "\n")
