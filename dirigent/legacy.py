"""Reading data written before the English rename.

Up to version 0.1 the Dirigent used German names for keys, values, event kinds, backlog
columns and commands. ``legacy_names.json`` maps every such identifier to its English
name. Inputs from outside the package (project file, backlog, catalog, playbooks in a
project, journal entries, verdicts written by a model) pass through ``translate`` so that
older projects keep working. Only exact identifiers from the table are translated; free
text stays as it is.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any


@lru_cache(maxsize=1)
def table() -> dict[str, str]:
    return json.loads((Path(__file__).parent / "legacy_names.json").read_text(encoding="utf-8"))


def name(value: str) -> str:
    """English name for an old identifier, or the value itself."""
    return table().get(value, value)


def translate(value: Any) -> Any:
    """Translate keys and identifier values of nested dicts and lists."""
    if isinstance(value, dict):
        return {name(k) if isinstance(k, str) else k: translate(v) for k, v in value.items()}
    if isinstance(value, list):
        return [translate(v) for v in value]
    if isinstance(value, str):
        return name(value)
    return value
