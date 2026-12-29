"""Preflight check before every run (operating rhythm, step 1; DI-09).

Checks: journal and imprint, emergency stop, catalog resolvable, executors available
and declared, keys present (names only), check command valid and green on the
main branch, acceptance not on the model of the implementation, budget valid.
A problem is an obstacle; the run does not start then.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from . import gitops, usage_limit
from .executor.contract import CAPABILITIES, process_execute, environment_build
from .backlog import Package
from .common import DirigentError, home, json_read, json_write
from .project import check_command_read
from .stop import imprint_verify, stop_active

if TYPE_CHECKING:
    from .machine import Machine


def _entry(result: str, check: str, text: str) -> dict[str, Any]:
    return {"result": result, "check": check, "text": text}


def verify(machine: "Machine", package: Package | None = None, check_command_execute: bool = True) -> list[dict[str, Any]]:
    project = machine.project
    findings: list[dict[str, Any]] = []

    if stop_active(project.name):
        findings.append(_entry("obstacle", "stop", "emergency stop active"))
    try:
        deviation = imprint_verify(project)
        if deviation:
            findings.append(_entry("obstacle", "imprint", deviation))
        else:
            findings.append(_entry("ok", "journal", "journal readable, imprint matches"))
    except DirigentError as error:
        findings.append(_entry("obstacle", "journal", str(error)))

    if not gitops.is_repository(project.path):
        findings.append(_entry("obstacle", "repository", f"{project.path} is not a Git repository"))
        return findings

    notice = machine.flow.notice_descriptive()
    findings.append(_entry("ok", "playbook", f"{machine.flow.name} {machine.flow.version} checked"
                            + (f"; {notice}" if notice else "")))
    limits = usage_limit.all_active()
    for name, limit in sorted(limits.items()):
        findings.append(_entry("warning", "usage_limit", f"{name}: usage limit until {limit['until']}"
                                + (" (estimated)" if limit.get("estimated") else "")))

    if machine.options.unattended:
        from . import isolation, envelope

        data, _, error = envelope.load(project.name)
        for text in error:
            findings.append(_entry("obstacle", "envelope", text))
        if data is not None:
            if isolation.active(data["isolation"]):
                obstacles = isolation.ready(data["isolation"])
                for text in obstacles:
                    findings.append(_entry("obstacle", "isolation", text))
                if not obstacles:
                    findings.append(_entry("ok", "isolation", f"container {data['isolation']['image']} ready"))
                # DI-41: net targets enforced or explicitly not
                if data["isolation"].get("net_guard"):
                    net_obstacles = isolation.guard_ready(data["isolation"])
                    for text in net_obstacles:
                        findings.append(_entry("obstacle", "net", text))
                    if not net_obstacles:
                        findings.append(_entry("ok", "net", "net guard running: only " + ", ".join(data["net_targets"])))
                elif data["isolation"].get("net", "bridge") != "none":
                    findings.append(_entry("warning", "net", "net_targets are not enforced: the executor reaches "
                                            "every target; enter net_guard in isolation and run dirigent net"))
            else:
                findings.append(_entry("warning", "isolation",
                                        "without a container: " + data["isolation"]["reasoning"]))

    for message in machine.budget().messages:
        findings.append(_entry("warning", "budget", message))
    if machine.budget().run_amount is None:
        findings.append(_entry("warning", "budget", "no budget per run set"))

    # Executors: available, declared, approved
    used: dict[str, set[str]] = {}
    if package is not None and package.track == "performance":
        try:
            check_command_read(project.settings_main_branch().get("measure_command"))
        except DirigentError as error:
            findings.append(_entry("obstacle", "measure_command", f"{package.id} takes the performance track, needs a "
                                    f"measure_command in .claude/workflow.json: {error}"))
    if package is not None:
        plan = machine.plan(package)
        for line in plan:
            if line["type"] not in ("execution", "verdict", "swarm"):
                continue
            if line.get("warning"):
                findings.append(_entry("warning", "second_review", f"{line['stage']}/{line['role']} does not run: {line['warning']}"))
                continue
            if line["executor"] == "missing":
                findings.append(_entry("obstacle", "catalog", f"{line['stage']}/{line['role']}: no allowed catalog entry"))
                continue
            used.setdefault(line["executor"], set()).add(f"{line['stage']}/{line['role']}")
            if not line["available"]:
                findings.append(_entry("obstacle", "executor",
                                        f"{line['executor']} for {line['stage']}/{line['role']} not available: "
                                        + "; ".join(line["notices"])))
        for stage in machine.flow.stages:
            other = stage.raw.get("other_model_as")
            if not other:
                continue
            work = next((z for z in plan if z["stage"] == other), None)
            check = next((z for z in plan if z["stage"] == stage.name), None)
            if work and check and work["model"] == check["model"] and work["executor"] != "missing":
                findings.append(_entry("obstacle", "model_rule",
                                        f"{stage.name} and {other} plan the same model {check['model']}"))
    for name, stages in sorted(used.items()):
        exe = machine.directory.fetch(name)
        if exe is None:
            continue
        capable = exe.capabilities()
        unexplained = [f for f in CAPABILITIES if f not in capable]
        if unexplained:
            findings.append(_entry("warning", "capabilities", f"{name}: not declared and blocked: {', '.join(unexplained)}"))
        net_roles = [r for s in machine.flow.stages for r in machine.flow.roles_for(s, machine.strictness(s.name))
                       if f"{s.name}/{r}" in stages and "net" in ((machine.flow.roles.get(r) or {}).get("capabilities") or [])]
        if net_roles and "net" in capable and not capable["net"][0]:
            findings.append(_entry("warning", "net", f"{name}: capability net cannot be applied per role ({capable['net'][1]}); "
                                    f"concerns {', '.join(sorted(set(net_roles)))}"))
        for required in machine.catalog.executor.get(name, {}).get("required", []):
            if required not in os.environ:
                findings.append(_entry("obstacle", "keys", f"{name}: environment variable {required} missing"))
    # installed but not approved: warning, no tick
    approved = {e.executor for e in machine.catalog.entries if e.allowed_for(project.name, bool(project.settings.get("private")))}
    for name in machine.directory.names():
        exe = machine.directory.fetch(name)
        if exe and exe.kind == "agent" and exe.available()[0] and name not in approved:
            findings.append(_entry("warning", "approval", f"{name} is installed but not approved for {project.name}"))
    for entry in machine.catalog.entries:
        if entry.executor in used and not entry.comparison:
            findings.append(_entry("warning", "comparison", f"catalog entry {entry.name} has no comparison run"))

    # check command
    try:
        command = check_command_read(project.settings_main_branch().get("check_command"))
    except DirigentError as error:
        findings.append(_entry("obstacle", "check_command", str(error)))
        return findings
    if check_command_execute:
        findings.append(_check_command_on_main_branch(machine, command))
    return findings


def _check_command_on_main_branch(machine: "Machine", command: list[str]) -> dict[str, Any]:
    project = machine.project
    commit = gitops.commit_of(project.path, project.main_branch)
    if not commit:
        return _entry("obstacle", "check_command", f"main branch {project.main_branch} missing")
    cache = project.home_dir / "preflight.json"
    known = json_read(cache, {}) or {}
    keys = f"{commit}:{' '.join(command)}"
    if known.get(keys) == "green":
        return _entry("ok", "check_command", f"check command green on {project.main_branch} (commit {commit[:10]}, already checked)")
    folder = home() / "workdir" / project.name / "_preflight"
    if folder.exists():
        gitops.git(project.path, "worktree", "remove", "--force", str(folder), verify=False)
    gitops.git(project.path, "worktree", "add", "-q", "--detach", str(folder), commit)
    try:
        run = process_execute(command, folder, environment_build([], {"PYTHONDONTWRITEBYTECODE": "1"}), int(project.settings.get("timeout_seconds", 3600)))
    finally:
        gitops.git(project.path, "worktree", "remove", "--force", str(folder), verify=False)
    if run.code == 0 and not run.aborted:
        known = {keys: "green"}
        json_write(cache, known)
        return _entry("ok", "check_command", f"check command green on {project.main_branch} (commit {commit[:10]})")
    return _entry("obstacle", "check_command",
                    f"check command red on {project.main_branch} (exit code {run.code}): {(run.error or run.output).strip()[-300:]}")
