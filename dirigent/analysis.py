"""Analysing a run: timeline of a package from the journal (DI-69).

Only computed, without a model: events with number, time and text, plus duration per stage,
cost, failures and the causes of the ways back. Every line names the number in the
journal, so you can look it up there.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import findings as findings_module
from .common import DirigentError, time_read

if TYPE_CHECKING:
    from .machine import Machine

FAILURE = {"error", "discarded", "aborted", "given_up", "usage_limit", "limited", "loop"}


def _first_line(text: Any, length: int = 120) -> str:
    line = str(text or "").strip().splitlines()[0] if str(text or "").strip() else ""
    return line[:length] + ("…" if len(line) > length else "")


def _cost(e: dict[str, Any]) -> tuple[float, str] | None:
    cost = e.get("cost") or {}
    if isinstance(cost, dict) and isinstance(cost.get("amount"), (int, float)):
        return float(cost["amount"]), str(cost.get("unit") or "")
    return None


def _line(e: dict[str, Any], red_evidence_items: list[str]) -> str | None:
    kind = e["kind"]
    if kind == "run_started":
        return f"run {e.get('run')} started, budget {e.get('budget')} {e.get('unit', '')}".rstrip()
    if kind == "stage_reached":
        return f"→ {e.get('stage')}" + (" (end)" if e.get("end") else f" (round {e.get('round', 0)})")
    if kind == "step_finished":
        parts = [f"{e.get('stage')}/{e.get('role', '?')}: {e.get('status')}"]
        model = (e.get("reported") or {}).get("model") or e.get("entry")
        if model:
            parts.append(str(model))
        cost = _cost(e)
        if cost:
            parts.append(f"{cost[0]:.4f} {cost[1]}".rstrip())
        if isinstance(e.get("duration"), (int, float)):
            parts.append(f"{e['duration']:.0f} s")
        verdict = (e.get("analysis") or {}).get("verdict")
        if verdict:
            parts.append(f"verdict {verdict}")
        if e.get("reason"):
            parts.append(_first_line(e["reason"], 80))
        return ", ".join(parts)
    if kind == "evidence":
        return f"evidence {e.get('evidence_kind')}: {e.get('result')}" + (f" ({e['reason']})" if e.get("reason") else "")
    if kind == "rework":
        return f"back to {e.get('target') or '?'} after {e.get('check')}: {cause(e, red_evidence_items)}"
    if kind == "hold":
        return f"hold {e.get('reason')}: {_first_line(e.get('text'))}"
    if kind == "approval":
        return f"approval {e.get('reason')}" + (f" ({e['decision']})" if e.get("decision") else "")
    if kind == "state":
        return f"state {e.get('state')}"
    if kind == "finding":
        b = e.get("finding") or {}
        return f"finding {b.get('key_id')} [{b.get('kind')}, {b.get('severity')}] by {b.get('role')}"
    if kind in ("pull_request", "merge_observed", "partial_result"):
        return {"pull_request": f"Pull Request {e.get('url') or ''}".rstrip(), "merge_observed": "merge observed",
                "partial_result": f"partial result {e.get('file')}"}[kind]
    if kind == "ci_snapshot":
        return f"CI {e.get('result')}" + (f": {', '.join(e['red'])}" if e.get("red") else "")
    if kind == "run_finished":
        return f"run finished: {e.get('result')}"
    if kind in ("notice", "blocked", "budget_message", "usage_limit"):
        return f"{kind}: {_first_line(e.get('text') or e.get('reason') or e.get('tier'))}"
    return None


def cause(rework: dict[str, Any], red_evidence_items: list[str]) -> str:
    """Classifies a way back: which check triggered it."""
    if rework.get("check") == "evidence":
        return "evidence red: " + (", ".join(red_evidence_items) if red_evidence_items else _first_line(rework.get("text"), 80))
    return f"verdict {rework.get('check')}: {_first_line(rework.get('text'), 80)}"


def analyze(machine: "Machine", package_id: str) -> dict[str, Any]:
    events = [e for e in machine.events() if e.get("package") == package_id]
    if not events:
        raise DirigentError(f"The journal has nothing on {package_id}")
    lines: list[dict[str, Any]] = []
    red: list[str] = []
    cost: dict[str, float] = {}
    stage_seconds: dict[str, float] = {}
    failures: list[dict[str, Any]] = []
    ways_back: dict[str, int] = {}
    runs = rounds = 0
    for e in events:
        kind = e["kind"]
        if kind == "stage_reached" and e.get("stage") == "evidence":
            red = []
        if kind == "evidence" and e.get("result") == "failed":
            red.append(str(e.get("evidence_kind")))
        if kind == "run_started":
            runs += 1
        if kind == "stage_reached":
            rounds = max(rounds, int(e.get("round") or 0))
        if kind == "step_finished":
            amount = _cost(e)
            if amount:
                cost[amount[1]] = round(cost.get(amount[1], 0.0) + amount[0], 6)
            if isinstance(e.get("duration"), (int, float)):
                stage_seconds[e.get("stage") or "?"] = stage_seconds.get(e.get("stage") or "?", 0.0) + e["duration"]
            if e.get("status") in FAILURE:
                failures.append({"no": e["no"], "stage": e.get("stage"), "role": e.get("role"),
                                     "status": e.get("status"), "reason": _first_line(e.get("reason"), 200)})
        if kind == "rework":
            if e.get("check") == "evidence":
                keys = "evidence red: " + (", ".join(sorted(set(red))) or "not given")
            else:
                keys = f"verdict {e.get('check')}"
            ways_back[keys] = ways_back.get(keys, 0) + 1
        text = _line(e, list(red))
        if text:
            lines.append({"no": e["no"], "time": e["time"], "text": text})
    begin, end = time_read(events[0]["time"]), time_read(events[-1]["time"])
    ps = machine.package_state(package_id)
    return {
        "package": package_id,
        "state": ps.get("state"),
        "waits": (ps.get("waits") or {}).get("reason"),
        "runs": runs,
        "rounds": rounds,
        "duration_seconds": round((end - begin).total_seconds()),
        "cost": cost,
        "stage_seconds": {k: round(v, 1) for k, v in stage_seconds.items()},
        "failures": failures,
        "ways_back": ways_back,
        "finding_causes": findings_module.causes(list(ps["findings"].values())),
        "lines": lines,
    }


def text(analysis: dict[str, Any]) -> str:
    a = analysis
    cost = ", ".join(f"{amount:.4f} {unit}".rstrip() for unit, amount in sorted(a["cost"].items())) or "no"
    lines = [
        f"# Analysis {a['package']}",
        "",
        f"State {a['state'] or 'open'}" + (f", waits for {a['waits']}" if a["waits"] else "")
        + f". Runs {a['runs']}, rounds {a['rounds']}, duration {a['duration_seconds']} s, cost {cost}.",
    ]
    if a["stage_seconds"]:
        lines.append("Time per stage: " + ", ".join(f"{k} {v:.0f} s" for k, v in a["stage_seconds"].items()) + ".")
    if a["ways_back"]:
        lines.append("Ways back: " + "; ".join(f"{k} ({n}×)" for k, n in a["ways_back"].items()) + ".")
    if a["failures"]:
        lines.append("Failures: " + "; ".join(
            f"Nr. {f['no']} {f['stage']}/{f['role']} {f['status']}" + (f" ({f['reason']})" if f["reason"] else "")
            for f in a["failures"]) + ".")
    u = a["finding_causes"]
    if any(u.values()):
        lines.append(f"Findings by cause: context {u['context']}, verdict {u['verdict']}, not given {u['without']}.")
    lines += ["", "## Timeline", ""]
    lines += [f"{z['no']:>5}  {z['time'][11:19]}  {z['text']}" for z in a["lines"]]
    return "\n".join(lines) + "\n"
