"""Shared types and helpers of the flow machine."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import json
import re
import secrets
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import legacy
from . import backlog as backlog_module
from . import findings as findings_module
from . import isolation, notification, gitops, envelope, net_guard, usage_limit, redact, swarm, guard
from .playbook import Playbook, Stage
from .executor import Directory
from .executor.contract import Assignment, Result, ProcessBook, process_execute, environment_build
from .backlog import Package
from .budget import Budget
from .common import DirigentError, home, now, fits, lock, time_read, time_text
from .catalog import Entry, Catalog, Choice, choose
from .project import Project, check_command_read
from .journal import JournalError
from .frame import Frame, address_find
from .stop import imprint_verify, stop_active
from .gates import NOTES_DIR, evidence_valid, evidence_gate, diff_verify
from .state import STATES, fold

ERROR_SERIES = 6
INCOMPLETE = "incomplete"
CLOSING_WORDS = re.compile(r"\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\s+#\d+", re.IGNORECASE)


@dataclass
class RunResult:
    result: str  # completed, waits, blocked, stopped, limited, obstacle, no_package, running_already
    text: str
    package: str | None = None

    def __str__(self) -> str:
        head = f"{self.package}: " if self.package else ""
        return f"{head}{self.result} – {self.text}"


@dataclass
class Options:
    unattended: bool = False
    roles: dict[str, str] = field(default_factory=dict)
    preflight: bool = True
    max_beats: int = 100


@dataclass
class Outcome:
    """Result of a single step as the machine sees it."""

    status: str
    halt: RunResult | None = None
    result: Result | None = None
    analysis: dict[str, Any] | None = None
    reported: dict[str, Any] | None = None


class Halt(Exception):
    def __init__(self, result: RunResult):
        super().__init__(str(result))
        self.result = result


def _key_id(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", text)


def json_block(text: str) -> dict[str, Any] | None:
    """Reads the last JSON block from notes (```json … ``` or {…})."""
    blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text or "", re.DOTALL)
    candidates = list(reversed(blocks))
    if not candidates:
        start = max((text or "").rfind("{\"verdict\""), (text or "").rfind("{\"urteil\""))
        if start >= 0:
            candidates.append(text[start:])
    for candidate in candidates:
        try:
            value = legacy.translate(json.loads(candidate))
        except json.JSONDecodeError:
            try:
                value = legacy.translate(json.JSONDecoder().raw_decode(candidate)[0])
            except json.JSONDecodeError:
                continue
        if isinstance(value, dict):
            return value
    return None


def models_equal(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    a, b = a.lower().split("/")[-1], b.lower().split("/")[-1]
    return a == b or a.startswith(b) or b.startswith(a)

def note_path_rel(folder: Path, path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return str(Path(path).relative_to(folder)).replace("\\", "/")
    except ValueError:
        return str(path)


def shortcuts(text: str) -> list[str]:
    """Lines under the heading "Shortcuts" (or the older "Abkürzungen") in the notes."""
    hits = re.search(r"^#+\s*(?:Shortcuts|Abk(?:ü|ue)rzungen)\s*$(.*?)(^#|\Z)", text or "", re.MULTILINE | re.DOTALL | re.IGNORECASE)
    if not hits:
        return []
    lines = [z.strip(" -*\t") for z in hits.group(1).splitlines()]
    return [z for z in lines if z and z.lower() not in ("none", "none.", "no", "keine", "keine.", "-")][:20]
