"""Mock: a fake executor for the tests of the core.

It needs no agent program and no key. Its behavior is set in a
script (JSON), per ``stage.role`` a list of actions that are used up
in order; the last one applies to all further calls::

    {"steps": {"implementation.implementer": [{"files": {"calculator.py": "..."}}]},
     "cost": 0.01, "calls": "/path/calls.jsonl"}

Fields of an action: files, delete, note, verdict, findings, reasoning,
status (also usage_limit, with until), cost (number or null for unknown), unit, model (null: reports
none), commands (null: no command log), calls (list of [command, error or null], for the
loop guard), hang (seconds), crash.
"""

from __future__ import annotations

import json
import threading
import os
import sys
from pathlib import Path
from typing import Any

from .. import loopguard
from ..common import json_read, lock, time_text
from .contract import Assignment, Executor, Result, ProcessBook, process_execute

_MISSING = object()


_COUNTER_LOCK = threading.Lock()


class Crash(BaseException):
    """Simulated crash in the middle of a step (for property tests)."""


class Mock(Executor):
    name = "mock"
    kind = "mock"

    def __init__(self, script: dict[str, Any] | str | Path | None = None, name: str = "mock"):
        self.name = name
        if script is None:
            script = os.environ.get("DIRIGENT_MOCK") or os.environ.get("DIRIGENT_ATTRAPPE")
        if isinstance(script, (str, Path)):
            script = json_read(Path(script), {}) or {}
        self.script: dict[str, Any] = script or {}

    def capabilities(self) -> dict[str, tuple[bool, str]]:
        return {
            "write": (True, "writes files as the script says"),
            "resume": (False, "no sessions"),
            "halt": (True, "process for 'hang' can be ended"),
            "cost_signal": (True, "as the script says"),
            "model_signal": (True, "as the script says"),
            "command_log": (True, "as the script says"),
        }

    def available(self) -> tuple[bool, str]:
        return True, ""

    def version(self) -> str | None:
        return "mock-1"

    # ---------------------------------------------------------------------

    def _calls_path(self) -> Path | None:
        path = self.script.get("calls")
        return Path(path) if path else None

    def _call_number(self, keys: str, assignment: Assignment) -> int:
        path = self._calls_path()
        if path is None:
            with _COUNTER_LOCK:
                counter = self.script.setdefault("_counter", {})
                counter[keys] = counter.get(keys, 0) + 1
                return counter[keys]
        with lock(path.with_suffix(".lock")):
            so_far = 0
            if path.exists():
                for line in path.read_text(encoding="utf-8").splitlines():
                    if line.strip() and json.loads(line).get("keys") == keys:
                        so_far += 1
            with path.open("a", encoding="utf-8") as file:
                file.write(
                    json.dumps({"keys": keys, "step": assignment.step, "time": time_text(), "model": assignment.model})
                    + "\n"
                )
        return so_far + 1

    def _action(self, assignment: Assignment) -> dict[str, Any]:
        steps = self.script.get("steps", {})
        keys = f"{assignment.stage}.{assignment.role}"
        listing = steps.get(keys, steps.get(assignment.stage, steps.get("*", [{}])))
        if isinstance(listing, dict):
            listing = [listing]
        number = self._call_number(keys, assignment)
        return dict(listing[min(number, len(listing)) - 1]) if listing else {}

    def execute(self, assignment: Assignment, book: ProcessBook | None = None) -> Result:
        action = self._action(assignment)
        if action.get("crash_before"):
            raise Crash("Mock crashes before the work")
        if action.get("hang"):
            run = process_execute(
                [sys.executable, "-c", f"import time; time.sleep({float(action['hang'])})"],
                assignment.workdir,
                dict(os.environ),
                assignment.timeout,
                book,
                {"step": assignment.step, "package": assignment.package, "executor": self.name},
            )
            if run.aborted:
                return Result(status="aborted", reason=run.aborted, duration=run.duration)
        watch = loopguard.Watch(assignment.loop_limit, assignment.loop_earlier)
        for command, error in action.get("calls") or []:
            if watch.add(command, error):
                return Result(status="loop", reason=watch.text, cost={"amount": 0.0, "unit": self.script.get("unit", "USD")},
                              commands=[c for c, _ in action["calls"]], calls=watch.pairs)
        for path, content in (action.get("files") or {}).items():
            target = assignment.workdir / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        for path in action.get("delete") or []:
            (assignment.workdir / path).unlink(missing_ok=True)
        if action.get("crash"):
            raise Crash("Mock crashes in the middle of the step")

        note = action.get("note", f"Mock: {assignment.stage}/{assignment.role} done.")
        if "verdict" in action or "findings" in action:
            verdict = {
                "verdict": action.get("verdict"),
                "findings": action.get("findings", []),
                "reasoning": action.get("reasoning", {}),
            }
            note += "\n\n```json\n" + json.dumps(verdict, ensure_ascii=False, indent=2) + "\n```\n"
        assignment.note_path.parent.mkdir(parents=True, exist_ok=True)
        assignment.note_path.write_text(note, encoding="utf-8")

        cost_value = action.get("cost", self.script.get("cost", 0.0))
        cost = None
        if cost_value is not None:
            cost = {"amount": float(cost_value), "unit": action.get("unit", self.script.get("unit", "USD"))}
        model = action.get("model", assignment.model or self.script.get("model", "mock-model"))
        reported = None if model is None else {"program": "mock", "version": "mock-1", "model": model}
        commands = action.get("commands", [])
        return Result(
            status=action.get("status", "ok"),
            text=note,
            notes=assignment.note_path,
            cost=cost,
            quantities=action.get("quantities"),
            reported=reported,
            commands=commands,
            tools=list(action.get("tools", [])),
            reason=action.get("reason", ""),
            until=action.get("until"),
            calls=watch.pairs,
        )
