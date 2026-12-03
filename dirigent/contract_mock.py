"""Fake programs for the contract matrix without keys (DI-15).

Call: ``python -m dirigent.contract_mock claude|opencode|codex [arguments]``.
They print the documented output formats, create a file on request
and sleep on request so that halting can be checked. They do not replace a
live run: whether the real program delivers the same formats is shown only by
``dirigent contract --live``.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path


def _assignment(arguments: list[str]) -> str:
    if not sys.stdin.isatty():
        try:
            text = sys.stdin.read()
        except OSError:
            text = ""
        if text.strip():
            return text
    return arguments[-1] if arguments else ""


def _model(arguments: list[str], standard: str) -> str:
    for switches in ("--model", "-m"):
        if switches in arguments:
            return arguments[arguments.index(switches) + 1]
    return standard


def main(arguments: list[str]) -> int:
    program, rest = arguments[0], arguments[1:]
    if "--version" in rest:
        print(f"{program}-mock 0.0.1")
        return 0
    assignment = _assignment(rest)
    if "SLEEP" in assignment:
        time.sleep(120)
    if "proof.txt" in assignment:
        Path("proof.txt").write_text("OK\n", encoding="utf-8")
    model = _model(rest, f"{program}-model")
    if program == "claude":
        events = [
            {"type": "system", "subtype": "init", "model": model, "claude_code_version": "0.0.1", "session_id": "s-1"},
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}},
            {"type": "result", "subtype": "success", "is_error": False, "result": "completed", "total_cost_usd": 0.001,
             "usage": {"input_tokens": 10, "output_tokens": 5}, "session_id": "s-1"},
        ]
    elif program == "opencode":
        events = [
            {"type": "step_start", "part": {"sessionID": "s-1"}},
            {"type": "tool_use", "part": {"tool": "bash", "state": {"input": {"command": "ls"}}}},
            {"type": "text", "part": {"text": "completed"}},
            {"type": "step_finish", "part": {"cost": 0.001, "tokens": {"input": 10, "output": 5}, "modelID": model}},
        ]
    else:
        events = [
            {"type": "thread.started", "thread_id": "t-1"},
            {"type": "item.completed", "item": {"type": "command_execution", "command": "ls"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "completed"}},
            {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 5}},
        ]
    for event in events:
        print(json.dumps(event), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
