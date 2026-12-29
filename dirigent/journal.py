"""Continuous journal per project with a hash chain.

Every line in ``docs/flow/journal.jsonl`` is an event. Every event
carries the hash of the previous one; a gap or change shows up on reading. The
state of a project comes only from this journal (DI-14).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path
from typing import Any, Iterable

from . import legacy
from . import redact
from .common import DirigentError, hash_text, home, canonical, lock, time_text

START = "0" * 64

# Event kinds the core knows. An unknown event is an error,
# so that a typo does not silently shift a state.
KINDS = {
    "project_created",
    "idea",
    "scope_set",
    "scope_changed",
    "run_started",
    "run_finished",
    "estimate",
    "stage_reached",
    "step_started",
    "step_finished",
    "role_skipped",
    "net_rejected",
    "tool",
    "evidence",
    "finding",
    "finding_status",
    "open_question",
    "backlog_proposal",
    "rework",
    "state",
    "hold",
    "approval",
    "blocked",
    "budget_message",
    "stop",
    "stop_lifted",
    "guard",
    "guard_trial_run",
    "pull_request",
    "merge_observed",
    "ci_snapshot",
    "issues_read",
    "variants",
    "target_result",
    "improvement",
    "improvement_result",
    "deviation",
    "mirror",
    "comparison",
    "playbook_migration",
    "notice",
    "usage_limit",
    "lessons_chosen",
    "notification",
    "reminder",
    "partial_result",
    "swarm",
    "wave",
    "knowledge",
    "plan",
    "handoff",
}


class JournalError(DirigentError):
    """The journal is unreadable or the hash chain is broken."""


def event_hash(event: dict[str, Any]) -> str:
    without = {k: v for k, v in event.items() if k not in ("hash", "sig")}
    return hash_text(canonical(without))


# DI-71: signature per event. Anyone allowed to write the file can recompute the hash chain alone;
# the signature also needs the key in the Dirigent's home folder, outside every repository.
def keys(create: bool = True) -> bytes | None:
    path = home() / "keys" / "journal.key"
    if path.is_file():
        return bytes.fromhex(path.read_text(encoding="ascii").strip())
    if not create:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    value = secrets.token_bytes(32)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="ascii") as file:
        file.write(value.hex() + "\n")
    return value


def signature(keys_value: bytes, event_hash_value: str) -> str:
    return hmac.new(keys_value, event_hash_value.encode("ascii"), hashlib.sha256).hexdigest()


def signatures_verify(events: list[dict[str, Any]], keys_value: bytes | None) -> dict[str, Any]:
    """Counts signed and unsigned events; names the numbers with a wrong signature."""
    wrong, without = [], []
    for e in events:
        if "sig" not in e:
            without.append(e["no"])
        elif keys_value is None or not hmac.compare_digest(e["sig"], signature(keys_value, e["hash"])):
            wrong.append(e["no"])
    return {"count": len(events), "without_signature": without, "wrong": wrong, "keys": keys_value is not None}


class Journal:
    def __init__(self, path: Path, lock_path: Path | None = None):
        self.path = Path(path)
        self.lock_path = lock_path or self.path.with_name(".journal.lock")

    # Reading ---------------------------------------------------------------

    def read(self) -> list[dict[str, Any]]:
        """Reads all events and checks the chain. Errors halt."""
        if not self.path.exists():
            return []
        try:
            text = self.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise JournalError(f"journal {self.path} unreadable: {error}") from error
        lines = text.splitlines()
        if lines and not text.endswith("\n"):
            # Last line without a line end: another process is writing right now (wave).
            # It counts only once complete; a break before it stays an error.
            try:
                json.loads(lines[-1])
            except json.JSONDecodeError:
                lines = lines[:-1]
        events: list[dict[str, Any]] = []
        previously = START
        for number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError as error:
                raise JournalError(f"journal line {number} is not JSON") from error
            if event.get("previously", event.get("vorher")) != previously:
                raise JournalError(f"journal line {number}: hash chain broken")
            if event.get("hash") != event_hash(event):
                raise JournalError(f"journal line {number}: content changed")
            previously = event["hash"]
            events.append(legacy.translate(event) if "vorher" in event else event)
        return events

    def last_hash(self) -> str:
        events = self.read()
        return events[-1]["hash"] if events else START

    # Writing ---------------------------------------------------------------

    def append(self, kind: str, **data: Any) -> dict[str, Any]:
        return self.several([(kind, data)])[-1]

    def several(self, entries: Iterable[tuple[str, dict[str, Any]]], before_write=None) -> list[dict[str, Any]]:
        """Appends events. ``before_write(so_far, new)`` runs under the
        lock, after the hashes are fixed and before the file is written."""
        entries = list(entries)
        for kind, _ in entries:
            if kind not in KINDS:
                raise DirigentError(f"Unknown event kind {kind!r}")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with lock(self.lock_path):
            so_far = self.read()
            number = so_far[-1]["no"] if so_far else 0
            previously = so_far[-1]["hash"] if so_far else START
            value = keys()
            new = []
            for kind, data in entries:
                number += 1
                event = {"no": number, "time": time_text(), "kind": kind, **redact.data(data), "previously": previously}
                event["hash"] = event_hash(event)
                event["sig"] = signature(value, event["hash"])
                previously = event["hash"]
                new.append(event)
            if before_write is not None:
                before_write(so_far, new)
            with self.path.open("a", encoding="utf-8", newline="\n") as file:
                for event in new:
                    file.write(canonical(event) + "\n")
                file.flush()
        return new
