"""Moving files written before the English rename to their new places (DI-79).

Up to version 0.1 the Dirigent stored its data under German names, in its home folder
(``projekte.json``, ``schluessel/protokoll.key`` …) and in each project (``docs/ablauf/``).
``home_folder`` and ``project_folder`` move such files to the new names, once, when the old
path exists and the new one does not. JSON files in the home folder are translated with
``legacy.translate``. The journal is not rewritten, because its hash chain covers every line;
``Journal.read`` translates old events when it reads them.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import legacy

# Order matters: a folder moves before the files inside it.
HOME_MOVES = [
    ("projekte.json", "projects.json"),
    ("schluessel/protokoll.key", "keys/journal.key"),
    ("projekte", "projects"),
    ("arbeitsordner", "workdir"),
    ("netz", "net"),
    ("huellen", "envelopes"),
    ("stopp", "stop"),
    ("stop/_alle.json", "stop/_all.json"),
    ("benachrichtigung.json", "notification.json"),
    ("nutzungsgrenzen.json", "usage_limits.json"),
    ("vertrag.json", "contract.json"),
    ("uebersicht-laeufe", "overview-runs"),
    ("vergleich-cache", "comparison-cache"),
    ("vergleiche", "comparisons"),
    ("nachtlauf", "night_run"),
    ("night_run/letzter.json", "night_run/last.json"),
    ("night_run/nacht.log", "night_run/night.log"),
]

# Inside home/projects/<name>/
PROJECT_HOME_MOVES = [
    ("prozesse", "processes"),
    ("reservierungen.json", "reservations.json"),
    ("spiegel.json", "mirror.json"),
    ("abdruck.json", "imprint.json"),
    ("vorab.json", "preflight.json"),
]

# Inside the project repository
PROJECT_MOVES = [
    ("docs/ablauf", "docs/flow"),
    ("docs/flow/protokoll.jsonl", "docs/flow/journal.jsonl"),
    ("docs/flow/zustand.json", "docs/flow/state.json"),
    ("docs/flow/hindernisse.md", "docs/flow/obstacles.md"),
    ("docs/flow/lektionen.jsonl", "docs/flow/lessons.jsonl"),
    ("docs/flow/belege", "docs/flow/evidence_items"),
    ("docs/flow/teilergebnisse", "docs/flow/partial_results"),
    ("docs/flow/schwarm", "docs/flow/swarm"),
    ("docs/flow/berichte", "docs/flow/reports"),
    ("docs/ideen", "docs/ideas"),
]
# ``docs/uebergabe`` stays: the German session plugin writes there too (see handoff.py).

_DONE: set[str] = set()


def _moves(base: Path, moves: list[tuple[str, str]]) -> list[str]:
    moved = []
    for old, new in moves:
        source, target = base / old, base / new
        if source.exists() and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(source, target)
            moved.append(f"{old} -> {new}")
    return moved


def _translate_json(path: Path) -> bool:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    new = legacy.translate(data)
    if new == data:
        return False
    path.write_text(json.dumps(new, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return True


def home_folder(base: Path) -> list[str]:
    """Moves and translates old files in the home folder; returns what changed."""
    key = f"home:{base}"
    if key in _DONE:
        return []
    _DONE.add(key)
    if not (base / "projekte.json").exists() and not (base / "projekte").is_dir():
        return []
    changed = _moves(base, HOME_MOVES)
    projects = base / "projects"
    if projects.is_dir():
        for folder in projects.iterdir():
            if folder.is_dir():
                changed += [f"projects/{folder.name}/{m}" for m in _moves(folder, PROJECT_HOME_MOVES)]
    for path in sorted(base.rglob("*.json")):
        if "workdir" in path.relative_to(base).parts:
            continue
        if _translate_json(path):
            changed.append(f"translated {path.relative_to(base)}")
    return changed


def project_folder(path: Path) -> list[str]:
    """Moves old files in a project repository to the new names; returns what changed."""
    key = f"project:{path}"
    if key in _DONE:
        return []
    _DONE.add(key)
    if not (path / "docs" / "ablauf").is_dir() and not (path / "docs" / "ideen").is_dir():
        return []
    return _moves(path, PROJECT_MOVES)


def _new_part(part: str) -> str:
    stem, dot, suffix = part.partition(".")
    return legacy.name(stem) + dot + suffix


def playbook_folder(folder: Path) -> list[str]:
    """Converts a playbook written before the rename (``paket.json``, ``tore/``, ``rollen/``).

    Every file moves to a path whose parts are translated with the legacy table, and every
    JSON file is translated; text paths inside ``package.json`` follow the moved files.
    """
    folder = Path(folder)
    if not (folder / "paket.json").is_file() or (folder / "package.json").exists():
        return []
    moved: dict[str, str] = {}
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        old = path.relative_to(folder).as_posix()
        new = "/".join(_new_part(part) for part in old.split("/"))
        moved[old] = new
    changed = []
    for old, new in moved.items():
        source, target = folder / old, folder / new
        if new != old:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(source, target)
            changed.append(f"{old} -> {new}")
        if target.suffix == ".json":
            try:
                data = json.loads(target.read_text(encoding="utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            data = _paths(legacy.translate(data), moved)
            target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for path in sorted((p for p in folder.rglob("*") if p.is_dir()), reverse=True):
        if not any(path.iterdir()):
            path.rmdir()
    return changed


def _paths(value, moved: dict[str, str]):
    if isinstance(value, dict):
        return {k: _paths(v, moved) for k, v in value.items()}
    if isinstance(value, list):
        return [_paths(v, moved) for v in value]
    if isinstance(value, str) and value in moved:
        return moved[value]
    return value
