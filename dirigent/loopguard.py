"""Loop guard: the same command with the same error for the third time halts (DI-82).

A step that runs one failing command again and again costs money and gets nowhere. The code
notices it from the command log, without a model: it compares the command and its whole output,
cleaned of what changes by itself (durations, times, addresses, temporary folders). Different
numbers in an assertion are a different error: something moved. If the command succeeds in
between, or you approve, the count starts again.

With Claude Code, Codex and OpenCode the guard reads along while the program is running and
ends it. The evidence gate and script stages count across the rounds of a package.

Idea from microsoft/TokenEconomizer (MIT), tokeneconomizer/loopguard, state 7cdeb26; own code. There a
model judges after many calls and the turn is never stopped; here a fixed rule halts.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Iterable

from . import redact
from .common import hash_text

STANDARD_COUNT = 3
# Pairs per step in the journal; enough to recognize a repetition in the next round.
AT_MOST_PAIRS = 200

_FLEETING = [
    (re.compile(r"\x1b\[[0-9;]*[A-Za-z]"), ""),
    (re.compile(r"\b\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d)?([.,]\d+)?(Z|[+-]\d\d:?\d\d)?"), "<time>"),
    (re.compile(r"\b\d\d:\d\d:\d\d([.,]\d+)?\b"), "<time>"),
    (re.compile(r"\b\d+([.,]\d+)?\s*(ns|µs|us|ms|s|sec|secs|seconds?|minutes?)\b"), "<duration>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<address>"),
    (re.compile(r"(/tmp|/var/folders|/private/tmp)/[^\s:'\")]+"), "<temporary>"),
    (re.compile(r"(?i)[a-z]:\\[^\s'\"]*\\temp\\[^\s:'\")]+"), "<temporary>"),
]

# Command and output of one finished call; ``None`` as output means the command succeeded.
Call = tuple[str, "str | None"]


def error_key(output: str) -> str | None:
    """Fingerprint of an error; ``None`` without any text, because nothing can be compared then."""
    text = output or ""
    for pattern, replacement in _FLEETING:
        text = pattern.sub(replacement, text)
    text = re.sub(r"\s+", " ", re.sub(r"(?i)\bexit code:? \d+", "", text)).strip()
    return hash_text(text)[:16] if text else None


def pair(command: str, output: str | None) -> list[Any]:
    """What the journal keeps of a call: fingerprints only, never contents."""
    key = hash_text(re.sub(r"\s+", " ", command).strip())[:16]
    return [key, None if output is None else error_key(output) or ""]


def reached(pairs: Iterable[Any], limit: int) -> bool:
    """Did any command fail ``limit`` times with the same error without a success in between?"""
    counts: dict[str, dict[str, int]] = {}
    for entry in pairs:
        command, error = entry[0], entry[1]
        if error is None:
            counts.pop(command, None)
        elif error:  # an error without text is not comparable and does not count
            errors = counts.setdefault(command, {})
            errors[error] = errors.get(error, 0) + 1
            if errors[error] >= limit:
                return True
    return False


def count(settings: dict[str, Any]) -> int:
    """Limit from ``loop_guard`` of the project file; 0 means off. Invalid values fall back to the default."""
    spec = settings.get("loop_guard")
    if spec is False or (isinstance(spec, dict) and spec.get("off")):
        return 0
    try:
        value = int((spec or {}).get("count", STANDARD_COUNT)) if isinstance(spec, dict) else STANDARD_COUNT
    except (TypeError, ValueError):
        return STANDARD_COUNT
    return value if value >= 2 else STANDARD_COUNT


def report(command: str, output: str, limit: int) -> str:
    """Text of the hold: command and last line of the error, redacted and short."""
    lines = [line.strip() for line in redact.text(output or "").splitlines() if line.strip()]
    short = re.sub(r"\s+", " ", redact.text(command)).strip()[:200]
    return f"same command with the same error {limit} times: {short}" + (f" | {lines[-1][:200]}" if lines else "")


class Watch:
    """Collects the calls of one step; ``line`` returns True as soon as the limit is reached."""

    def __init__(self, limit: int, earlier: list[Any] | None = None,
                 calls: Callable[[dict[str, Any], dict[str, str]], list[Call]] | None = None):
        self.limit = limit
        self.earlier = list(earlier or [])
        self.calls = calls
        self.pairs: list[list[Any]] = []
        self.text = ""
        self._pending: dict[str, str] = {}

    def add(self, command: str, output: str | None) -> bool:
        self.pairs.append(pair(command, output))
        if self.limit and not self.text and output is not None and reached(self.earlier + self.pairs, self.limit):
            self.text = report(command, output, self.limit)
        return bool(self.text)

    def line(self, line: str) -> bool:
        """One line of the running program. What cannot be read does not count."""
        if self.calls is None or not line.lstrip().startswith("{"):
            return bool(self.text)
        try:
            event = json.loads(line)
            found = self.calls(event, self._pending) if isinstance(event, dict) else []
        except (ValueError, TypeError, AttributeError, KeyError):
            return bool(self.text)
        for command, output in found:
            self.add(command, output)
        return bool(self.text)


# --- Reading the output of the agent programs -----------------------------------------------


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "\n".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return str(content or "")


def claude_calls(event: dict[str, Any], pending: dict[str, str]) -> list[Call]:
    """``tool_use`` of Bash and the matching ``tool_result`` in the stream-json of Claude Code."""
    parts = (event.get("message") or {}).get("content")
    found: list[Call] = []
    for part in parts if isinstance(parts, list) else []:
        if not isinstance(part, dict):
            continue
        if event.get("type") == "assistant" and part.get("type") == "tool_use" and part.get("name") == "Bash":
            pending[str(part.get("id"))] = str((part.get("input") or {}).get("command", ""))
        elif event.get("type") == "user" and part.get("type") == "tool_result":
            command = pending.pop(str(part.get("tool_use_id")), None)
            if command is not None:
                found.append((command, _text(part.get("content")) if part.get("is_error") else None))
    return found


def codex_calls(event: dict[str, Any], pending: dict[str, str]) -> list[Call]:
    """``item.completed`` with ``command_execution`` of ``codex exec --json``."""
    item = event.get("item") or {}
    if event.get("type") != "item.completed" or item.get("type") != "command_execution":
        return []
    command = item.get("command")
    command = " ".join(map(str, command)) if isinstance(command, list) else str(command or "")
    code = item.get("exit_code")
    if code is None:  # declined or without a result
        return []
    return [(command, None if code == 0 else _text(item.get("aggregated_output")))]


def opencode_calls(event: dict[str, Any], pending: dict[str, str]) -> list[Call]:
    """``tool_use`` of bash with the exit code in ``metadata.exit`` of ``opencode run --format json``."""
    part = event.get("part") or {}
    if event.get("type") != "tool_use" or part.get("tool") != "bash":
        return []
    state = part.get("state") or {}
    code = (state.get("metadata") or {}).get("exit")
    if code is None:
        return []
    return [(str((state.get("input") or {}).get("command", "")), None if code == 0 else _text(state.get("output")))]
