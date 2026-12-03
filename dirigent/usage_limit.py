"""Usage limits of the executors: detect, remember, wait for the reset.

A used-up quota (Claude: "usage limit reached", Codex: "You've
hit your usage limit", HTTP 429) is not a failure of the work. It does not count
as an attempt, not into the failure series, and does not trigger an escalation to a
stronger tier. The executor counts as unavailable until the reported reset;
the catalog may switch to another executor in the meantime.
If none has quota left, the package waits with the reason
``usage_limit`` and continues by itself after the reset.

The limits are stored per executor in ``$DIRIGENT_HOME/usage_limits.json``,
because a quota applies to all projects.

Idea taken from openrig (``agent-state-taxonomy.md``,
``claude-status-line.md``, Apache-2.0), rewritten.
"""

from __future__ import annotations

import datetime as _dt
import re
from typing import Any

from .common import home, now, json_read, json_write, lock, time_read, time_text

# Without a readable reset time, wait this long.
STANDARD_WAIT_MINUTES = 60

_DETECT = re.compile(
    r"(usage[ _-]?limit|rate[ _-]?limit(?:ed)?|hit your (?:usage )?limit|limit reached|"
    r"too many requests|\b429\b|quota (?:exceeded|reached)|rate_limit_error|at_limit|"
    r"Nutzungsgrenze|Kontingent (?:erreicht|aufgebraucht))",
    re.IGNORECASE,
)
# Limits no reset lifts: billing, credit.
_NO_RESET = re.compile(r"(insufficient_quota|billing|credit balance|payment required|\b402\b)", re.IGNORECASE)


def _path():
    return home() / "usage_limits.json"


def _time_of_day_next(hour: int, minute: int, base: _dt.datetime) -> _dt.datetime:
    target = base.replace(hour=hour % 24, minute=minute, second=0, microsecond=0)
    if target <= base:
        target += _dt.timedelta(days=1)
    return target


def reset_read(text: str, base: _dt.datetime | None = None) -> _dt.datetime | None:
    """Reads the reset time from a message. Unknown means None."""
    base = base or now()
    # Claude (older): "Claude AI usage limit reached|1764158400"
    hits = re.search(r"limit reached\|(\d{10})", text, re.IGNORECASE)
    if hits:
        return _dt.datetime.fromtimestamp(int(hits.group(1)), tz=_dt.timezone.utc)
    hits = re.search(r"(?:reset|retry|try again)[^\n]{0,20}?(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)",
                        text, re.IGNORECASE)
    if hits:
        try:
            value = _dt.datetime.fromisoformat(hits.group(1).replace("Z", "+00:00"))
            return value if value.tzinfo else value.replace(tzinfo=base.tzinfo)
        except ValueError:
            pass
    # "resets in 2h 30m", "try again in 45 minutes", "retry after 120 seconds"
    hits = re.search(r"(?:resets?|try again|retry(?: after)?)\s+in\s+((?:\d+\s*(?:d|h|m|s|days?|hours?|hrs?|minutes?|mins?|seconds?|secs?)\s*,?\s*(?:and\s*)?)+)",
                        text, re.IGNORECASE)
    if not hits:
        hits = re.search(r"retry[- ]after[:\s]+((?:\d+\s*(?:s|seconds?)?))", text, re.IGNORECASE)
    if hits:
        seconds = 0
        for numeric, unit in re.findall(r"(\d+)\s*([a-z]*)", hits.group(1), re.IGNORECASE):
            unit = (unit or "s").lower()
            factor = 86400 if unit.startswith("d") else 3600 if unit.startswith("h") else 60 if unit.startswith("m") else 1
            seconds += int(numeric) * factor
        if seconds:
            return base + _dt.timedelta(seconds=seconds)
    # "resets 4pm", "resets at 4:30 PM (Europe/Berlin)", "try again at 16:00"
    hits = re.search(r"(?:resets?|try again|retry)\s+(?:at\s+)?(?:[A-Z][a-z]{2} \d{1,2},?\s+)?(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?"
                        r"(?:\s*\(([A-Za-z_]+/[A-Za-z_/+-]+)\))?", text, re.IGNORECASE)
    if hits and (hits.group(2) or hits.group(3)):
        hour = int(hits.group(1))
        minute = int(hits.group(2) or 0)
        ampm = (hits.group(3) or "").lower().replace(".", "")
        if ampm == "pm" and hour < 12:
            hour += 12
        if ampm == "am" and hour == 12:
            hour = 0
        if hour < 24 and minute < 60:
            # The time applies in the named zone, otherwise in the zone of this machine,
            # because that is where the program that reports it runs. If a named zone
            # cannot be loaded (say Windows without tzdata), the reset is unknown: better the
            # default wait than a time that is hours off.
            zone = None
            if hits.group(4):
                try:
                    from zoneinfo import ZoneInfo

                    zone = ZoneInfo(hits.group(4))
                except Exception:  # noqa: BLE001 - zone not loadable
                    return None
            local_time = base.astimezone(zone) if zone else base.astimezone()
            return _time_of_day_next(hour, minute, local_time).astimezone(_dt.timezone.utc)
    return None


def detect(text: str, base: _dt.datetime | None = None) -> dict[str, Any] | None:
    """Detects a usage limit in the output or error text of an executor.

    Returns ``{"until": time or None, "notice": excerpt}`` or None.
    Billing errors do not count: no reset lifts them."""
    if not text:
        return None
    hits = _DETECT.search(text)
    if not hits or _NO_RESET.search(text):
        return None
    start = max(0, hits.start() - 80)
    notice = " ".join(text[start:hits.end() + 120].split())[:240]
    until = reset_read(text, base)
    return {"until": time_text(until) if until else None, "notice": notice}


def set_(executor: str, until: str | None, notice: str = "") -> str:
    """Remembers the limit of an executor. Returns the effective reset time."""
    since = now()
    effective = until or time_text(since + _dt.timedelta(minutes=STANDARD_WAIT_MINUTES))
    with lock(_path().with_suffix(".lock")):
        all_ = json_read(_path(), {}) or {}
        all_[executor] = {"until": effective, "since": time_text(since), "estimated": until is None, "notice": notice}
        json_write(_path(), all_)
    return effective


def active(executor: str) -> dict[str, Any] | None:
    """The executor's limit as long as it applies; otherwise None."""
    entry = (json_read(_path(), {}) or {}).get(executor)
    if not entry:
        return None
    try:
        if time_read(entry["until"]) <= now():
            return None
    except (KeyError, ValueError):
        return None
    return entry


def all_active() -> dict[str, dict[str, Any]]:
    all_ = json_read(_path(), {}) or {}
    return {name: e for name, e in all_.items() if active(name)}


def lift(executor: str | None = None) -> None:
    with lock(_path().with_suffix(".lock")):
        all_ = json_read(_path(), {}) or {}
        if executor is None:
            all_ = {}
        else:
            all_.pop(executor, None)
        json_write(_path(), all_)
