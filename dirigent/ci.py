"""Reading the state of a pull request's checks (CI) (DI-67).

Via ``gh pr checks`` the Dirigent only reads whether the pull request's checks are green,
red or still pending, and reports that. The merge stays with the human.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from .executor.contract import process_execute, environment_build

RED = {"fail", "cancel"}


def gh_checks(folder: Path, branch: str) -> tuple[int, str]:
    """Calls ``gh pr checks``; tests replace this function. Code -1: gh missing."""
    if not shutil.which("gh"):
        return -1, ""
    run = process_execute(["gh", "pr", "checks", branch, "--json", "name,bucket,link"], folder,
                              environment_build(["GH_TOKEN", "GITHUB_TOKEN"]), 120)
    return run.code, run.output if run.output.strip() else run.error


def analyze(entries: list[dict[str, Any]]) -> dict[str, Any]:
    red = sorted(str(e.get("name", "?")) for e in entries if e.get("bucket") in RED)
    open_ = sorted(str(e.get("name", "?")) for e in entries if e.get("bucket") == "pending")
    if red:
        result = "failed"
    elif open_:
        result = "running"
    elif entries:
        result = "passed"
    else:
        result = "none"
    return {"result": result, "red": red, "open": open_}


def read(folder: Path, branch: str) -> dict[str, Any]:
    """Result ``passed``, ``failed``, ``running``, ``none`` or ``not_checked``."""
    code, output = gh_checks(folder, branch)
    if code == -1:
        return {"result": "not_checked", "red": [], "open": [], "reason": "gh not found"}
    try:
        data = json.loads(output or "")
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, list):
        # gh reports "no checks reported" with an error code and without JSON.
        if "no checks" in (output or "").lower():
            return {"result": "none", "red": [], "open": []}
        return {"result": "not_checked", "red": [], "open": [], "reason": f"gh pr checks ended with {code}"}
    return analyze([e for e in data if isinstance(e, dict)])


def text(snapshot: dict[str, Any]) -> str:
    if snapshot["result"] == "failed":
        return "CI red: " + ", ".join(snapshot["red"])
    if snapshot["result"] == "running":
        return "CI still running: " + ", ".join(snapshot["open"])
    if snapshot["result"] == "passed":
        return "CI green"
    if snapshot["result"] == "none":
        return "no CI checks reported"
    return "CI not checked" + (f" ({snapshot['reason']})" if snapshot.get("reason") else "")

