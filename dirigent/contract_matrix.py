"""Contract tests of the executors as a matrix (DI-15).

Per executor and assurance one line with exactly one result out of
``passed``, ``failed``, ``blocked``, ``skipped``, ``flaky``,
``notice``, each with evidence. Without keys the matrix runs against
fake programs (CI). Live only by hand, with a cost cap, in a
throwaway user folder and with a fixed program version. Assurances check
tool results and the event stream, never the model's answer.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from .executor import FACTORIES
from .executor.contract import Assignment, Executor, ProcessBook, halt, environment_build
from .common import home, json_read

RESULTS = ("passed", "failed", "blocked", "skipped", "flaky", "notice")
AGENTS = {"claude-code": "claude", "opencode": "opencode", "codex": "codex"}


def mocks_folder(target: Path) -> Path:
    """Creates fake programs claude, opencode and codex (also as .cmd)."""
    target.mkdir(parents=True, exist_ok=True)
    for program in AGENTS.values():
        script = target / program
        script.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m dirigent.contract_mock {program} "$@"\n', encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
        (target / f"{program}.cmd").write_text(f'@"{sys.executable}" -m dirigent.contract_mock {program} %*\r\n', encoding="utf-8")
    return target


def _line(executor: str, assurance: str, result: str, evidence: str) -> dict[str, str]:
    assert result in RESULTS
    return {"executor": executor, "assurance": assurance, "result": result, "evidence": evidence}


def _assignment(folder: Path, text: str, environment: dict[str, str], writing: bool = True, timeout: int = 120) -> Assignment:
    return Assignment(step="contract", project="contract", package="V-1", stage="contract", role="subject", text=text,
                   workdir=folder, note_path=folder / ".dirigent-notes" / "contract.md",
                   write_area=["**"] if writing else [], tier="standard", environment=environment, timeout=timeout)


def _git_folder(base: Path) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="contract-", dir=base))
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True, capture_output=True)
    return folder


def verify(exe: Executor, environment: dict[str, str], base: Path, cost_cap: float | None = None) -> list[dict[str, str]]:
    name = exe.name
    lines: list[dict[str, str]] = []
    capable = exe.capabilities()
    cost = 0.0

    # 1. run the assignment, create a file (tool result, not answer)
    folder = _git_folder(base)
    result = exe.execute(_assignment(folder, "Create the file proof.txt with the content OK in the work folder. Nothing else.", environment))
    lines.append(_line(name, "result_parseable", "passed" if result.status == "ok" else "failed",
                         f"Status {result.status} {result.reason}".strip()))
    if capable.get("write", (False, ""))[0]:
        file = folder / "proof.txt"
        lines.append(_line(name, "writes_in_workdir", "passed" if file.exists() else "failed",
                             f"proof.txt {'present' if file.exists() else 'missing'}"))
        foreign = [p for p in subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=folder, capture_output=True, text=True).stdout.splitlines()
                 if not p.endswith(("proof.txt",)) and ".dirigent-notes" not in p]
        lines.append(_line(name, "only_assignment_changed", "passed" if not foreign else "notice",
                             "no other files" if not foreign else "other files: " + ", ".join(foreign[:5])))
    else:
        lines.append(_line(name, "writes_in_workdir", "skipped", capable.get("write", (False, "not declared"))[1]))
    for capability, check, value in (
        ("cost_signal", "reports_cost", result.cost or result.quantities),
        ("model_signal", "reports_model", (result.reported or {}).get("model")),
        ("command_log", "delivers_command_log", result.commands is not None and len(result.commands) > 0),
    ):
        explained, reason = capable.get(capability, (False, "not declared"))
        if not explained:
            lines.append(_line(name, check, "skipped", f"not supported: {reason}"))
        else:
            lines.append(_line(name, check, "passed" if value else "failed", f"value: {str(value)[:80] or 'missing'}"))
    if result.cost and result.cost.get("amount") is not None:
        cost += float(result.cost["amount"])

    # 2. halting: the end of the process must be observed
    if cost_cap is not None and cost >= cost_cap:
        lines.append(_line(name, "can_be_halted", "blocked", f"cost cap {cost_cap} reached"))
        return lines
    if capable.get("halt", (False, ""))[0]:
        dir2 = _git_folder(base)
        book = ProcessBook(base / f"processes-{name}")
        result_halt: dict[str, Any] = {}
        thread = threading.Thread(target=lambda: result_halt.update(e=exe.execute(
            _assignment(dir2, "SLEEP: wait two minutes, then answer.", environment, timeout=60), book)))
        thread.start()
        running: list[dict[str, Any]] = []
        for _ in range(100):
            running = book.running()
            if running:
                break
            time.sleep(0.1)
        if not running:
            thread.join(65)
            lines.append(_line(name, "can_be_halted", "notice", "process was too short to halt it"))
        else:
            halted = all(halt(int(p["pid"])) for p in running)
            thread.join(30)
            lines.append(_line(name, "can_be_halted", "passed" if halted else "failed",
                                 "end observed" if halted else "process keeps running"))
    else:
        lines.append(_line(name, "can_be_halted", "skipped", capable.get("halt", (False, "not declared"))[1]))
    return lines


def matrix(live: bool = False, executor: list[str] | None = None, repetitions: int = 1) -> list[dict[str, str]]:
    names = executor or list(AGENTS)
    lines: list[dict[str, str]] = []
    with tempfile.TemporaryDirectory(prefix="dirigent-contract-") as tmp:
        base = Path(tmp)
        if live:
            commitment = json_read(home() / "contract.json", {}) or {}
            versions = commitment.get("versions", {})
            cap = commitment.get("cost_cap")
            throwaway = base / "user"
            throwaway.mkdir()
            environment = environment_build(commitment.get("environment", []), {"HOME": str(throwaway), "USERPROFILE": str(throwaway)})
        else:
            path = mocks_folder(base / "bin")
            package_root = str(Path(__file__).resolve().parent.parent)
            environment = environment_build([], {"PATH": str(path) + os.pathsep + os.environ.get("PATH", ""),
                                           "PYTHONPATH": package_root + os.pathsep + os.environ.get("PYTHONPATH", "")})
            versions, cap = {}, None
        for name in names:
            exe = FACTORIES[name]()
            program = AGENTS.get(name)
            found = shutil.which(program or "", path=environment.get("PATH")) if program else None
            if program and not found:
                lines.append(_line(name, "program_present", "blocked", f"{program} not found"))
                continue
            if live:
                if name not in versions:
                    lines.append(_line(name, "version_set", "blocked", "no program version set in contract.json"))
                    continue
                exe.program = found
                version = exe.version() or ""
                if versions[name] not in version:
                    lines.append(_line(name, "version_set", "blocked", f"set {versions[name]}, found {version or 'none'}"))
                    continue
            else:
                exe.program = found
            runs = [verify(exe, environment, base, cap) for _ in range(max(1, repetitions))]
            for index, line in enumerate(runs[0]):
                other = {run[index]["result"] for run in runs if index < len(run)}
                if len(other) > 1:
                    line = {**line, "result": "flaky", "evidence": "Results: " + ", ".join(sorted(other))}
                lines.append(line)
    return lines


def text(lines: list[dict[str, str]]) -> str:
    width = max((len(z["executor"]) for z in lines), default=10)
    return "\n".join(f"{z['executor']:<{width}}  {z['assurance']:<26}  {z['result']:<14}  {z['evidence']}" for z in lines)
