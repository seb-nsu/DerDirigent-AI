"""Notification at holds and reminders of open holds.

When a package halts at a hold, the Dirigent sends a short message
via ntfy or a webhook. Delivery is best effort: if it fails,
that is recorded in the journal and the flow continues unchanged.

It is configured globally in ``$DIRIGENT_HOME/notification.json``, not in the
project, because address and token do not belong in the repository::

    {"kind": "ntfy", "url": "https://ntfy.sh/my-topic", "token_environment": "NTFY_TOKEN",
     "reminder": {"after_hours": 24, "at_most_hours": 168}}

    {"kind": "webhook", "url": "https://example.org/hook",
     "header_environment": {"Authorization": "WEBHOOK_AUTH"}}

A project switches it off with ``"notification": {"off": true}`` in
its project file; a project with ``"private": true`` sends only package and
reason, no text.

Reminders: if a package waits longer than ``after_hours``, a
reminder comes; the interval then doubles up to at most
``at_most_hours``. How long a hold has been waiting is computed from the journal
on reading and never stored.

Idea taken from openrig (``notification-dispatcher.ts``,
``workflow-deadline.ts``, ``queue-wake-ladder.ts``, Apache-2.0), rewritten.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import TYPE_CHECKING, Any, Callable

from . import redact
from .common import home, now, json_read, time_read

if TYPE_CHECKING:  # pragma: no cover
    from .machine import Machine

KINDS = ("ntfy", "webhook")
# If a package only waits for the reset of a quota, it does not need you.
WITHOUT_MESSAGE = {"usage_limit"}
STANDARD_AFTER_HOURS = 24.0
STANDARD_AT_MOST_HOURS = 168.0


def settings() -> dict[str, Any] | None:
    data = json_read(home() / "notification.json", None)
    if not isinstance(data, dict) or data.get("kind") not in KINDS or not data.get("url"):
        return None
    return data


def address_allowed(url: str) -> bool:
    """Only https, except on this machine."""
    parts = urllib.parse.urlparse(url)
    if parts.scheme == "https" and parts.hostname:
        return True
    return parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "::1")


def _http_send(target: dict[str, Any], title: str, text: str, important: bool) -> None:
    url = target["url"]
    if not address_allowed(url):
        raise ValueError(f"address not allowed (only https): {url}")
    head: dict[str, str] = {}
    if target["kind"] == "ntfy":
        data = text.encode("utf-8")
        # ntfy reads the title from the header; header lines must be latin-1.
        head["Title"] = title.encode("latin-1", "replace").decode("latin-1")
        head["Priority"] = "high" if important else "default"
        head["Tags"] = "dirigent"
        token = os.environ.get(target.get("token_environment") or "", "")
        if token:
            head["Authorization"] = f"Bearer {token}"
    else:
        data = json.dumps({"title": title, "text": text, "important": important, "source": "dirigent"},
                           ensure_ascii=False).encode("utf-8")
        head["Content-Type"] = "application/json"
        for name, variable in (target.get("header_environment") or {}).items():
            if os.environ.get(variable):
                head[name] = os.environ[variable]
    request = urllib.request.Request(url, data=data, headers=head, method="POST")
    with urllib.request.urlopen(request, timeout=10) as answer:  # noqa: S310 - address checked above
        answer.read()


# Tests replace this function.
send: Callable[[dict[str, Any], str, str, bool], None] = _http_send


def _disabled(machine: "Machine") -> bool:
    return bool((machine.settings.get("notification") or {}).get("off"))


def _deliver(machine: "Machine", package: str, reason: str, title: str, text: str, important: bool, kind: str) -> bool:
    target = settings()
    if target is None or _disabled(machine):
        return False
    title, text = redact.text(title), redact.text(text)
    try:
        send(target, title, text, important)
    except Exception as error:  # noqa: BLE001 - delivery must never disturb the flow
        machine.e("notification", package=package, reason=reason, occasion=kind, result="error",
                   error=str(error)[:300])
        return False
    machine.e("notification", package=package, reason=reason, occasion=kind, result="ok")
    return True


def hold(machine: "Machine", package: str, reason: str, text: str, needs: str = "") -> bool:
    """Reports a new hold. Returns whether anything was delivered."""
    if reason in WITHOUT_MESSAGE:
        return False
    from .state import REASONS_TEXT

    project = machine.project.name
    title = f"Dirigent {project}: {package} waits"
    if machine.settings.get("private"):
        content = f"{package}: {REASONS_TEXT.get(reason, reason)}"
    else:
        content = f"{package}: {REASONS_TEXT.get(reason, reason)}\n{text[:600]}"
        if needs:
            content += f"\nNeeds: {needs[:300]}"
    return _deliver(machine, package, reason, title, content, reason in ("stop", "guard", "budget"), "hold")


# --- Reminder ------------------------------------------------------------------------


def rules(target: dict[str, Any] | None = None) -> tuple[float, float]:
    target = target if target is not None else (settings() or {})
    reminder = target.get("reminder") or {}
    after = float(reminder.get("after_hours", STANDARD_AFTER_HOURS))
    at_most = float(reminder.get("at_most_hours", STANDARD_AT_MOST_HOURS))
    return max(after, 0.01), max(at_most, after)


def due_from(number: int, after: float, at_most: float) -> float:
    """Age in hours from which reminder number ``number`` (from 0) is due.

    Intervals: after, 2·after, 4·after, … at most ``at_most``."""
    return sum(min(after * (2 ** i), at_most) for i in range(number + 1))


def age_hours(since: str | None) -> float | None:
    if not since:
        return None
    return (now() - time_read(since)).total_seconds() / 3600


def overdue(waits: dict[str, Any] | None, after: float | None = None) -> bool:
    """Does a hold wait longer than the first reminder interval?"""
    if not waits or waits.get("reason") in WITHOUT_MESSAGE:
        return False
    age = age_hours(waits.get("since"))
    return age is not None and age >= (after if after is not None else rules()[0])


def remind(machine: "Machine") -> list[str]:
    """Sends due reminders. Returns one line per reminder."""
    target = settings()
    after, at_most = rules(target)
    lines = []
    for package_id, ps in sorted(machine.state()["packages"].items()):
        waits = ps.get("waits")
        if not waits or waits.get("reason") in WITHOUT_MESSAGE:
            continue
        age = age_hours(waits.get("since"))
        number = int(waits.get("reminders") or 0)
        if age is None or age < due_from(number, after, at_most):
            continue
        from .state import REASONS_TEXT, age_text

        text = (f"{package_id} waits since {age_text(waits.get('since'))}: {REASONS_TEXT.get(waits['reason'], waits['reason'])}."
                + (f"\nNeeds: {waits.get('needs')}" if waits.get("needs") else ""))
        delivered = _deliver(machine, package_id, waits["reason"],
                                f"Reminder Dirigent {machine.project.name}: {package_id}", text, False, "reminder")
        machine.e("reminder", package=package_id, reason=waits["reason"], number=number + 1,
                   age_hours=round(age, 1), delivered=delivered)
        lines.append(f"{machine.project.name} {package_id}: reminder {number + 1} ({'delivered' if delivered else 'only in the journal'})")
    return lines
