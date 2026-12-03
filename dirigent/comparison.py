"""Comparison runs for executors and playbooks (DI-12) with reuse
through a fingerprint (DI-21).

Every playbook has fixed tasks with an expected result
(``tasks/*.json``). ``dirigent comparison`` runs them for two settings
and puts them side by side per task: gates passed, rounds, findings by kind,
cost, duration. Only evidence counts, never statements of the executor.
The task set is frozen with a hash, the rule fixed before the run,
a defeat recorded and not deleted.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from . import __version__, legacy
from .playbook import Playbook
from .executor import Directory
from .common import DirigentError, hash_text, home, json_read, json_write, canonical, time_text

RESULTS = ("passed", "failed", "not_applicable", "not_executed")
RULE = "More passed tasks wins; on a tie fewer rounds, then lower cost. A side that did not run decides nothing."


@dataclass
class Side:
    name: str
    executor: str
    model: str | None = None
    acceptance_executor: str | None = None
    acceptance_model: str | None = None
    playbook: str | None = None

    @classmethod
    def read(cls, name: str, text: str) -> "Side":
        """Reads ``executor=claude-code,model=…,acceptance_model=…,playbook=…`` (the older German keys work too)."""
        values = {legacy.name(k.strip()): v.strip() for k, v in (part.split("=", 1) for part in text.split(",") if "=" in part)}
        if "executor" not in values:
            raise DirigentError(f"side {name}: executor missing")
        return cls(name=name, **{k: v for k, v in values.items() if k in cls.__dataclass_fields__})

    def phases(self, flow: Playbook) -> dict[str, Any]:
        phases: dict[str, Any] = {}
        for stage in flow.stages:
            if stage.type_ in ("execution", "verdict", "swarm"):
                phases[stage.name] = {"executor": self.executor}
                if self.model:
                    phases[stage.name]["model"] = self.model
        if "acceptance" in phases and (self.acceptance_executor or self.acceptance_model):
            phases["acceptance"] = {"executor": self.acceptance_executor or self.executor}
            if self.acceptance_model:
                phases["acceptance"]["model"] = self.acceptance_model
        return phases


def tasks_load(flow: Playbook) -> tuple[list[dict[str, Any]], str]:
    tasks = []
    for file in sorted((flow.folder / "tasks").glob("*.json")):
        tasks.append(json_read(file))
    if not tasks:
        raise DirigentError(f"playbook {flow.name} has no tasks for comparison runs")
    return tasks, hash_text(canonical(tasks))


def fingerprint(flow: Playbook, task: dict[str, Any], side: Side, repetitions: int) -> str:
    return hash_text(canonical({
        "package": flow.fingerprint(), "task": hash_text(canonical(task)), "executor": side.executor,
        "model": side.model, "acceptance": [side.acceptance_executor, side.acceptance_model],
        "repetitions": repetitions, "dirigent": __version__,
    }))


def _cache_path(imprint: str) -> Path:
    return home() / "comparison-cache" / f"{imprint}.json"


def cache_read(imprint: str) -> dict[str, Any] | None:
    try:
        data = json_read(_cache_path(imprint), None)
    except DirigentError:
        return None  # damaged storage counts as not present
    if not isinstance(data, dict) or data.get("status") != "analyzed" or data.get("fingerprint") != imprint:
        return None
    return data


def cache_write(imprint: str, result: dict[str, Any]) -> None:
    if result.get("result") == "not_executed":
        return  # an aborted baseline is never stored
    json_write(_cache_path(imprint), {**result, "status": "analyzed", "fingerprint": imprint})


@contextmanager
def _own_home(folder: Path) -> Iterator[None]:
    old = os.environ.get("DIRIGENT_HOME")
    os.environ["DIRIGENT_HOME"] = str(folder)
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("DIRIGENT_HOME", None)
        else:
            os.environ["DIRIGENT_HOME"] = old


def _comparison_catalog(catalog: Path | None, side: Side) -> dict[str, Any]:
    """For the comparison all entries are approved, including those of the side
    that are not yet in the catalog; that is the purpose of the comparison."""
    from .catalog import STANDARD_CATALOG, TIERS

    data = json_read(catalog or STANDARD_CATALOG, {}) or {}
    for entry in data.get("entries", []):
        entry["projects"] = ["*"]
        entry["private_allowed"] = True
    for executor in {side.executor, side.acceptance_executor or side.executor}:
        for tier in TIERS:
            if not any(e["executor"] == executor and e["tier"] == tier for e in data.get("entries", [])):
                data.setdefault("entries", []).append({"name": f"{executor}-{tier}", "tier": tier,
                                                          "executor": executor, "projects": ["*"], "private_allowed": True})
    return data


def _repo_create(folder: Path, task: dict[str, Any], side: Side, flow: Playbook, catalog: Path | None) -> None:
    folder.mkdir(parents=True)
    for path, content in (task.get("files") or {}).items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    lines = ["id;story;acceptance_criteria;size;risk;target;depends;status"]
    for p in task["backlog"]:
        criteria = "; ".join(p["criteria"]).replace('"', "'")
        lines.append(f"{p['id']};{p['story']};\"{criteria}\";{p.get('size', '')};{p.get('risk', '')};yes;;open")
    (folder / "docs").mkdir(exist_ok=True)
    (folder / "docs" / "backlog.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    command = [sys.executable if a == "{python}" else a for a in task["check_command"]]
    settings = {"name": "comparison", "check_command": command, "playbook": side.playbook or str(flow.folder),
                     "phases": side.phases(flow), "pull_request": {"open": False}, "strictness": task.get("strictness", "light")}
    settings["catalog"] = "catalog.json"
    (folder / "catalog.json").write_text(json.dumps(_comparison_catalog(catalog, side), indent=2), encoding="utf-8")
    (folder / "dirigent.json").write_text(json.dumps(settings, indent=2), encoding="utf-8")
    (folder / ".gitignore").write_text("__pycache__/\n.pytest_cache/\ndocs/flow/\n", encoding="utf-8")
    for arguments in (["init", "-q", "-b", "main"], ["add", "-A"],
                      ["-c", "user.name=Dirigent", "-c", "user.email=dirigent@localhost", "-c", "commit.gpgsign=false",
                       "commit", "-q", "-m", "Task"]):
        subprocess.run(["git", *arguments], cwd=folder, check=True, capture_output=True)


def task_execute(task: dict[str, Any], side: Side, flow: Playbook, workdir: Path,
                       directory: Directory | None = None, catalog: Path | None = None) -> dict[str, Any]:
    from .machine import Machine, Options
    from .project import Project, register

    if task.get("only_for") and side.executor not in task["only_for"]:
        return {"task": task["key_id"], "result": "not_applicable", "reason": f"only for {task['only_for']}"}
    repo = workdir / "repo"
    if workdir.exists():
        shutil.rmtree(workdir)
    _repo_create(repo, task, side, flow, catalog)
    with _own_home(workdir / "home"):
        register("comparison", repo, {"run": task.get("budget", 5.0), "unit": "USD"})
        project = Project.load("comparison")
        try:
            machine = Machine(project, directory=directory, options=Options(preflight=True))
            result = None
            for _ in range(5):
                result = machine.run(task["package"])
                if result.result != "completed":
                    break
        except Exception as error:  # noqa: BLE001 - abort means not executed
            return {"task": task["key_id"], "result": "not_executed", "reason": f"aborted: {error}"}
        state = machine.state()
        ps = state["packages"].get(task["package"]) or {}
        if result is None or result.result in ("limited", "obstacle", "stopped", "no_package"):
            return {"task": task["key_id"], "result": "not_executed",
                    "reason": f"{result.result if result else 'no run'}: {result.text if result else ''}"}
        events = machine.events()
        findings = Counter(b["kind"] for b in ps.get("findings", {}).values())
        duration = sum(float(e.get("duration") or 0) for e in events if e["kind"] == "step_finished")
        cost = ps.get("cost", {})
        expected = task.get("expected", {})
        evidenced = (ps.get("last_evidence") or {}).get("result") == "passed"
        met = evidenced
        if expected.get("state"):
            order = ["integrated", "done", "accepted", "shipped", "published"]
            is_ = ps.get("state")
            met = met and is_ in order and order.index(is_) >= order.index(expected["state"])
        if expected.get("waits"):
            met = met and (ps.get("waits") or {}).get("reason") == expected["waits"]
        return {
            "task": task["key_id"],
            "result": "passed" if met else "failed",
            "gates_passed": evidenced,
            "rounds": ps.get("rounds_total", 0),
            "findings": dict(findings),
            "cost": cost or None,
            "cost_unknown": ps.get("cost_unknown", 0),
            "duration": round(duration, 1),
            "run": result.result,
        }


def projection(flow: Playbook, tasks: list[dict[str, Any]], sides: list[Side], repetitions: int,
               catalog_value: float | None) -> str:
    steps = sum(1 for s in flow.stages if s.type_ in ("execution", "verdict")) * len(tasks) * len(sides) * repetitions
    if catalog_value is None:
        return f"{steps} steps; cost unknown (no estimate in the catalog)"
    return f"{steps} steps; estimated {steps * catalog_value:.2f} USD"


def decide(sides: dict[str, list[dict[str, Any]]]) -> str:
    values = {}
    for name, results in sides.items():
        if any(e["result"] == "not_executed" for e in results):
            return "no decision: at least one side did not run"
        passed = sum(1 for e in results if e["result"] == "passed")
        rounds = sum(e.get("rounds", 0) for e in results)
        cost = sum(sum((e.get("cost") or {}).values()) for e in results)
        values[name] = (-passed, rounds, cost)
    ranking = sorted(values, key=lambda n: values[n])
    if len(ranking) > 1 and values[ranking[0]] == values[ranking[1]]:
        return "Tie"
    return f"{ranking[0]} wins by the rule"


def compare(flow: Playbook, sides: list[Side], repetitions: int = 1,
                directory: Directory | None = None, catalog: Path | None = None) -> dict[str, Any]:
    tasks, quantities_hash = tasks_load(flow)
    key_id = f"V{time_text().replace(':', '').replace('-', '')}"
    store = home() / "comparisons" / f"{key_id}.json"
    report: dict[str, Any] = {
        "key_id": key_id, "begin": time_text(), "playbook": flow.name, "version": flow.version,
        "task_set": quantities_hash, "rule": RULE, "repetitions": repetitions,
        "sides": {s.name: s.__dict__ for s in sides}, "results": {}, "status": "running",
    }
    json_write(store, report)  # rule and task set are fixed before the run
    for side in sides:
        listing = []
        for task in tasks:
            imprint = fingerprint(flow, task, side, repetitions)
            old = cache_read(imprint)
            if old:
                listing.append({**{k: v for k, v in old.items() if k not in ("status", "fingerprint")}, "reused": True})
                continue
            runs = [task_execute(task, side, flow, home() / "comparisons" / key_id / side.name / f"{task['key_id']}-{n}",
                                         directory, catalog) for n in range(repetitions)]
            total = runs[0] if repetitions == 1 else _summarize(runs)
            cache_write(imprint, total)
            listing.append(total)
        report["results"][side.name] = listing
    report["decision"] = decide(report["results"])
    report["status"] = "analyzed"
    report["end"] = time_text()
    json_write(store, report)
    report["store"] = str(store)
    return report


def _summarize(runs: list[dict[str, Any]]) -> dict[str, Any]:
    if any(l["result"] == "not_executed" for l in runs):
        return next(l for l in runs if l["result"] == "not_executed")
    passed = sum(1 for l in runs if l["result"] == "passed")
    return {**runs[0], "result": "passed" if passed == len(runs) else "failed",
            "passed_of": f"{passed}/{len(runs)}"}


def table(report: dict[str, Any]) -> str:
    lines = [f"comparison {report['key_id']} · task set {report['task_set'][:12]} · rule: {report['rule']}", ""]
    names = list(report["results"])
    lines.append("Task | " + " | ".join(names))
    lines.append("--- | " + " | ".join("---" for _ in names))
    tasks = [e["task"] for e in report["results"][names[0]]]
    for index, task in enumerate(tasks):
        cells = []
        for name in names:
            e = report["results"][name][index]
            if e["result"] in ("not_executed", "not_applicable"):
                cells.append(f"{e['result']} ({e.get('reason', '')[:60]})")
            else:
                cost = e.get("cost")
                cells.append(f"{e['result']}, gates {'yes' if e['gates_passed'] else 'no'}, {e['rounds']} rounds, "
                              f"findings {e['findings'] or 0}, cost {cost or 'missing'}, {e['duration']} s")
        lines.append(f"{task} | " + " | ".join(cells))
    lines += ["", f"Decision: {report['decision']}"]
    return "\n".join(lines)
