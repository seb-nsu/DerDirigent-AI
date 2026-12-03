"""Backlog: packages with acceptance criteria, size, risk and relation to the release target.

Read is a CSV file with semicolons (like ``docs/backlog.csv``) or a
JSON list. The order in the file is the order by value.
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import legacy
from .common import DirigentError

SIZES = ("small", "medium", "large")
RISKS = ("low", "medium", "high")
COMPLETED = {"completed", "done", "accepted", "dropped", "discarded"}
# Planning dial (idea from openrig, planning-dial.md): P0 mini requirements,
# P1 specification (default), P2 plus research before freezing, P3 plus
# cross-check of the plan by a non-author, P4 plus blind draft and comparison.
PLANNING = ("P0", "P1", "P2", "P3", "P4")


@dataclass
class Package:
    id: str
    story: str
    criteria: list[str]
    size: str | None = None
    risk: str | None = None
    target: bool | None = None
    depends: list[str] = field(default_factory=list)
    status: str = "open"
    epic: str = ""
    release: str = ""
    slices: list[str] = field(default_factory=list)
    planning: str = "P1"
    area: list[str] = field(default_factory=list)
    track: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def criteria_text(self) -> str:
        return "\n".join(f"- K{number}: {text}" for number, text in enumerate(self.criteria, start=1))


def _criteria(text: str) -> list[str]:
    parts = [t.strip() for t in re.split(r";\s*|\n+", text or "") if t.strip()]
    return parts


def _choice(value: str | None, allowed: tuple[str, ...]) -> str | None:
    if not value:
        return None
    value = value.strip().lower().replace("ß", "ss")
    for candidate in allowed:
        if value.startswith(candidate):
            return candidate
    return None


def _yes_no(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None or str(value).strip() == "":
        return None
    return str(value).strip().lower() in ("yes", "true", "1", "x", "yes")


def _listing(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(w).strip() for w in value if str(w).strip()]
    return [w.strip() for w in re.split(r"[,\s]+", str(value or "")) if w.strip()]


def _slices(value: Any) -> list[str]:
    parts = value if isinstance(value, list) else str(value or "").split(",")
    return list(dict.fromkeys(str(t).strip() for t in parts if str(t).strip()))


def _planning(value: Any) -> str:
    text = str(value or "").strip().upper()
    if not text:
        return "P1"
    if text not in PLANNING:
        raise DirigentError(f"planning {value!r} unknown; allowed are {', '.join(PLANNING)}")
    return text


def _area(value: Any) -> list[str]:
    """Path patterns in which a package may work (for parallel waves)."""
    parts = value if isinstance(value, list) else re.split(r"[,\s]+", str(value or ""))
    return [str(t).strip() for t in parts if str(t).strip()]


def _track(value: Any) -> str:
    """Track for refactoring or performance (DI-62); empty is the ordinary track of a new feature."""
    text = str(value or "").strip().lower()
    if text not in ("", "refactor", "performance"):
        raise DirigentError(f"track {value!r} unknown; allowed are refactor or performance")
    return text


def from_row(line: dict[str, Any]) -> Package:
    criteria = line.get("criteria") or line.get("acceptance_criteria") or ""
    return Package(
        id=str(line.get("id", "")).strip(),
        story=str(line.get("story") or line.get("title") or "").strip(),
        criteria=list(criteria) if isinstance(criteria, list) else _criteria(str(criteria)),
        size=_choice(line.get("size") or line.get("größe"), SIZES),
        risk=_choice(line.get("risk"), RISKS),
        target=_yes_no(line.get("target")),
        depends=_listing(line.get("depends") or line.get("abhängig")),
        status=str(line.get("status") or "open").strip().lower(),
        epic=str(line.get("epic") or ""),
        release=str(line.get("release") or ""),
        slices=_slices(line.get("slices")),
        planning=_planning(line.get("planning")),
        area=_area(line.get("area")),
        track=_track(line.get("track")),
        raw=dict(line),
    )


def read(path: Path) -> list[Package]:
    path = Path(path)
    if not path.exists():
        raise DirigentError(f"Backlog {path} is missing")
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix == ".json":
        try:
            lines = json.loads(text)
        except json.JSONDecodeError as error:
            raise DirigentError(f"Backlog {path} is not JSON") from error
    else:
        lines = list(csv.DictReader(io.StringIO(text), delimiter=";"))
    packages = [from_row(legacy.translate(z)) for z in lines]
    seen: set[str] = set()
    for package in packages:
        if package.id in seen:
            raise DirigentError(f"Package {package.id} appears twice in the backlog")
        seen.add(package.id)
    return packages


def find(packages: list[Package], package_id: str) -> Package:
    for package in packages:
        if package.id == package_id:
            return package
    raise DirigentError(f"Package {package_id} is not in the backlog")


def intake_gate(package: Package, rules: dict[str, Any]) -> list[str]:
    """Intake gate without a model. Returns the defects; empty means passed."""
    defects: list[str] = []
    if not re.fullmatch(rules.get("key_id", r"[A-Za-z]+-\d+"), package.id or ""):
        defects.append(f"id {package.id!r} does not match the format {rules.get('key_id')}")
    if not package.story:
        defects.append("story missing")
    if len(package.criteria) < int(rules.get("min_criteria", 1)):
        defects.append("acceptance criteria missing")
    total = " ".join(package.criteria).lower()
    for word in rules.get("must_contain", []):
        # "error case|Fehlerfall": one of the alternatives is enough (English and older German backlogs)
        if not any(w.strip().lower() in total for w in word.split("|")):
            defects.append(f"criteria name no {word.split('|')[0]}")
    for field in rules.get("required_fields", []):
        if getattr(package, field, None) in (None, "", []):
            defects.append(f"field {field} missing")
    return defects
