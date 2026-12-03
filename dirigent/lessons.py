"""Lessons and improvements in one shared format (DI-50, DI-51).

File: ``docs/flow/lessons.jsonl`` in the project, one JSON line per entry,
append only. For an ID the last line applies; so the history
of an entry stays readable. Fields (format version 1):

- ``format``: 1
- ``id``: ``L-01`` (lesson) or ``V-01`` (improvement from the retro; the letter stays for older files)
- ``kind``: ``lesson`` or ``improvement``
- ``date``: time of the line (ISO 8601)
- ``occasion``: what happened
- ``applies``: what applies from now on
- ``evidence``: reference to a finding, commit or figure
- ``keywords``: list of small words for the selection
- ``status``: ``proposal``, ``open``, ``confirmed``, ``effective``, ``not_effective``, ``discarded``
- ``source``: ``retro``, ``finding``, ``catch_up``, ``human``

The code selects, computes and writes; a model reads the selection only as
data in the assignment (frame after DI-10). Only the human can confirm or discard,
via the command line.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import legacy
from .common import DirigentError, now, time_text

if TYPE_CHECKING:
    from .project import Project

FORMAT = 1
FILE = "lessons.jsonl"
STATUS = ("proposal", "open", "confirmed", "effective", "not_effective", "discarded")
SOURCES = ("retro", "finding", "catch_up", "human")
# Only entries a human confirmed or that measurably worked go into assignments.
IN_ASSIGNMENT = ("confirmed", "effective")
STANDARD_COUNT = 3
# Context findings at the same place from which a proposal arises (DI-51)
CONTEXT_THRESHOLD = 2

_STOPWORDS = {
    "aber", "alle", "allem", "allen", "aller", "alles", "also", "auch", "auf", "aus", "bei", "beim", "bis", "dann",
    "das", "dass", "dem", "den", "der", "des", "die", "dies", "diese", "diesem", "diesen", "dieser", "doch", "durch",
    "ein", "eine", "einem", "einen", "einer", "eines", "für", "gibt", "hat", "hier", "ihr", "ihre", "im", "in", "ist",
    "jede", "jeder", "jedes", "kann", "kein", "keine", "mit", "muss", "nach", "nicht", "noch", "nur", "oder", "ohne",
    "sein", "sich", "sie", "sind", "soll", "über", "und", "uns", "unter", "vom", "von", "vor", "wann", "was", "weil",
    "wenn", "werden", "wie", "wird", "wir", "zum", "zur",
    # English
    "about", "after", "also", "been", "before", "both", "but", "can", "does", "each", "every", "from", "have", "here",
    "into", "just", "must", "never", "only", "other", "over", "should", "such", "than", "that", "the", "their",
    "them", "then", "there", "these", "they", "this", "those", "under", "until", "very", "were", "what", "when",
    "where", "which", "while", "will", "with", "without", "would", "your", "and", "for",
}


def path(project: "Project") -> Path:
    return project.store / FILE


def keywords(text: str, at_most: int = 12) -> list[str]:
    """Lowercase words of four characters or more without filler words, in order of appearance."""
    seen: list[str] = []
    for word in re.findall(r"[\wäöüß-]{4,}", (text or "").lower()):
        word = word.strip("-_")
        if len(word) < 4 or word in _STOPWORDS or word.isdigit() or word in seen:
            continue
        seen.append(word)
        if len(seen) >= at_most:
            break
    return seen


def lines(project: "Project") -> list[dict[str, Any]]:
    file = path(project)
    if not file.exists():
        return []
    result = []
    for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = legacy.translate(json.loads(line))
        except json.JSONDecodeError as error:
            raise DirigentError(f"{file.name} line {number} is not JSON") from error
        if isinstance(value, dict) and value.get("id"):
            result.append(value)
    return result


def snapshot(project: "Project") -> dict[str, dict[str, Any]]:
    """Per ID the latest state; earlier fields stay when the last line does not name them."""
    result: dict[str, dict[str, Any]] = {}
    for line in lines(project):
        result[line["id"]] = {**result.get(line["id"], {}), **line}
    return result


def _verify(entry: dict[str, Any]) -> None:
    if entry.get("kind") not in ("lesson", "improvement"):
        raise DirigentError("kind must be lesson or improvement")
    if entry.get("status") not in STATUS:
        raise DirigentError(f"status must be one of {', '.join(STATUS)}")
    if entry.get("source") is not None and entry["source"] not in SOURCES:
        raise DirigentError(f"source must be one of {', '.join(SOURCES)}")
    if not isinstance(entry.get("keywords", []), list):
        raise DirigentError("keywords must be a list")


def append(project: "Project", entry: dict[str, Any]) -> dict[str, Any]:
    so_far = snapshot(project).get(entry.get("id", ""), {})
    line = {"format": FORMAT, **{k: v for k, v in so_far.items() if k not in ("date", "format")}, **entry,
             "date": time_text(now())}
    _verify(line)
    file = path(project)
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a", encoding="utf-8") as output:
        output.write(json.dumps(line, ensure_ascii=False, sort_keys=True) + "\n")
    return line


def new_id(project: "Project", kind: str) -> str:
    prefix = "L" if kind == "lesson" else "V"
    numbers = [int(k.split("-")[1]) for k in snapshot(project) if k.startswith(prefix + "-") and k.split("-")[1].isdigit()]
    return f"{prefix}-{max(numbers, default=0) + 1:02d}"


def new(project: "Project", applies: str, occasion: str = "", evidence: str = "", keywords_listing: list[str] | None = None,
        status: str = "confirmed", source: str = "human", kind: str = "lesson", key_id: str | None = None) -> dict[str, Any]:
    if not applies.strip():
        raise DirigentError("A lesson needs the text of what applies from now on")
    return append(project, {
        "id": key_id or new_id(project, kind), "kind": kind, "occasion": occasion, "applies": applies, "evidence": evidence,
        "keywords": keywords_listing or keywords(f"{applies} {occasion}"), "status": status, "source": source,
    })


def status_set(project: "Project", key_id: str, status: str, evidence: str | None = None) -> dict[str, Any]:
    so_far = snapshot(project).get(key_id)
    if so_far is None:
        raise DirigentError(f"{key_id} does not exist in {FILE}")
    entry: dict[str, Any] = {"id": key_id, "status": status}
    if evidence:
        entry["evidence"] = evidence
    return append(project, entry)


def selection(entries: dict[str, dict[str, Any]], text: str, count: int = STANDARD_COUNT,
            bonus: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """The best-matching confirmed or effective entries for a text (pure, without a model).

    ``bonus`` comes from the knowledge graph (DI-61): points for lessons connected
    to the package through a file. They count like keyword hits."""
    words = set(keywords(text, at_most=40))
    bonus = bonus or {}
    if (not words and not bonus) or count <= 0:
        return []
    rated = []
    for entry in entries.values():
        if entry.get("status") not in IN_ASSIGNMENT:
            continue
        own = set(entry.get("keywords") or []) | set(keywords(f"{entry.get('applies', '')} {entry.get('occasion', '')}", 40))
        hits = len(words & own) + int(bonus.get(entry.get("id", ""), 0))
        if hits:
            rated.append((hits, entry.get("date", ""), entry))
    # with the same number of hits the newer entry first
    rated.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [e for _, _, e in rated[:count]]


def assignment_text(entries: list[dict[str, Any]]) -> str:
    lines_text = []
    for e in entries:
        line = f"- {e['id']} ({e.get('status')}): {e.get('applies', '')}"
        if e.get("occasion"):
            line += f" Occasion: {e['occasion']}"
        if e.get("evidence"):
            line += f" Evidence: {e['evidence']}"
        lines_text.append(line)
    return "\n".join(lines_text)


def _place(finding: dict[str, Any]) -> str:
    location = str(finding.get("location") or "").strip()
    return re.split(r"[:#(\s]", location, maxsplit=1)[0] if location else ""


def context_proposals(project: "Project", state: dict[str, Any]) -> list[dict[str, Any]]:
    """Turn context findings into proposals (DI-51).

    A finding with ``cause: context`` means: the assignment lacked knowledge. When
    at least ``CONTEXT_THRESHOLD`` such findings occur at the same file (across
    all packages), a lesson with status ``proposal`` arises. Only the human
    can confirm it; only then does it go into assignments.
    """
    per_place: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for package_id, ps in (state.get("packages") or {}).items():
        for finding in (ps.get("findings") or {}).values():
            if finding.get("cause") != "context":
                continue
            place = _place(finding)
            if place:
                per_place.setdefault(place, []).append((package_id, finding))
    present = {e.get("place") for e in snapshot(project).values() if e.get("source") == "finding"}
    new_created = []
    for place, findings in sorted(per_place.items()):
        if len(findings) < CONTEXT_THRESHOLD or place in present:
            continue
        evidence_items = ", ".join(f"{p} {b.get('key_id', '')}".strip() for p, b in findings[:5])
        cases = "; ".join(str(b.get("case") or b.get("proposal") or "")[:160] for _, b in findings[:3])
        entry = append(project, {
            "id": new_id(project, "lesson"), "kind": "lesson", "status": "proposal", "source": "finding",
            "place": place, "occasion": f"{len(findings)} findings with missing context at {place}: {cases}",
            "applies": f"Before changes to {place} name the assumptions that apply there in the assignment (proposal, please refine)",
            "evidence": evidence_items, "keywords": keywords(f"{place} {cases}"),
        })
        new_created.append(entry)
    return new_created
