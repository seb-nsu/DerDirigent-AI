"""State as a fold of the journal (DI-14).

The state file ``docs/flow/state.json`` is only a copy of this
fold. A test compares both; it is never edited by hand.
"""

from __future__ import annotations

from typing import Any, Iterable

from .common import time_read, now

STATES = ["integrated", "done", "accepted", "shipped", "published"]
# Only the human sets these states.
STATES_HUMAN = {"accepted", "shipped", "published"}

REASONS_TEXT = {
    "acceptance_confirm": "confirm acceptance",
    "merge": "Merge",
    "three_rounds": "three rounds reached",
    "tool_approval": "approval of a tool",
    "check_changed": "tests or check configuration changed",
    "may_have_run": "step without result, may have run",
    "discarded": "step discarded",
    "stop": "emergency stop",
    "budget": "Budget",
    "deviation": "imprint differs",
    "executor": "executor failed",
    "not_evidenced": "executor not evidenced",
    "envelope": "assignment outside the approval envelope",
    "guard": "guard",
    "backlog": "criterion wrong or unclear",
    "human": "stage for you",
    "playtest": "playtest by you",
    "real_test": "real test with real people by you",
    "external_effect": "step with unclear external effect",
    "merged_without_acceptance": "merged without confirmed acceptance",
    "usage_limit": "usage limit of the executor, continues after the reset",
    "incomplete": "reviewer needs information",
    "verdict_halt": "verdict needs your decision",
    "draft_divergent": "blind draft differs",
    "swarm": "swarm without a valid answer",
    "loop": "same command with the same error several times",
}


def _new_package(package_id: str) -> dict[str, Any]:
    return {
        "id": package_id,
        "state": None,
        "state_commit": None,
        "stage": None,
        "stage_round": 0,
        "open_steps": {},
        "waits": None,
        "blocked": None,
        "failures": {},
        "rework": None,
        "rounds_total": 0,
        "cost": {},
        "cost_unknown": 0,
        "findings": {},
        "pull_request": None,
        "merged": False,
        "ci": None,
        "last_evidence": None,
        "last_change": None,
        "models": {},
        "variants": None,
        "runs": 0,
        "finished": False,
        "partial": None,
    }


def fold(events: Iterable[dict[str, Any]]) -> dict[str, Any]:
    state: dict[str, Any] = {
        "playbook": None,
        "packages": {},
        "scope": None,
        "stop": None,
        "approvals": 0,
        "last_hash": None,
        "open_runs": {},
        "budget_messages": {},
        "improvements": {},
        "target_results": [],
        "guard_trial_run": None,
    }
    packages: dict[str, dict[str, Any]] = state["packages"]

    def package(pid: str) -> dict[str, Any]:
        if pid not in packages:
            packages[pid] = _new_package(pid)
        return packages[pid]

    for e in events:
        kind = e["kind"]
        state["last_hash"] = e["hash"]
        p = package(e["package"]) if e.get("package") else None
        if p is not None:
            p["last_change"] = e["time"]

        if kind == "project_created" or kind == "playbook_migration":
            state["playbook"] = {"name": e["playbook"], "version": e["version"]}
        elif kind == "scope_set":
            state["scope"] = {
                "release": e.get("release"),
                "target": e.get("target"),
                "baseline": list(e["packages"]),
                "current": list(e["packages"]),
                "changes": [],
                "set": e["time"],
            }
        elif kind == "scope_changed" and state["scope"] is not None:
            scope = state["scope"]
            for new in e.get("add", []):
                if new not in scope["current"]:
                    scope["current"].append(new)
            for dropped in e.get("drop", e.get("track", [])):
                if dropped in scope["current"]:
                    scope["current"].remove(dropped)
            scope["changes"].append(
                {"time": e["time"], "change": e["change"], "reason": e.get("reason")}
            )
        elif kind == "run_started":
            state["open_runs"][e["run"]] = {"package": e.get("package"), "since": e["time"]}
            if p is not None:
                p["runs"] += 1
        elif kind == "run_finished":
            state["open_runs"].pop(e["run"], None)
        elif kind == "stage_reached":
            p["stage"] = e["stage"]
            p["stage_round"] = e.get("round", 0)
            p["finished"] = bool(e.get("end"))
        elif kind == "step_started":
            p["open_steps"][e["step"]] = {
                k: e.get(k)
                for k in ("stage", "role", "executor", "model", "external_effect", "time", "run")
            }
            if e.get("rework_no") and p["rework"] and p["rework"]["no"] == e["rework_no"]:
                p["rework"]["used_up"] = True
        elif kind == "step_finished":
            open_ = p["open_steps"].pop(e["step"], None) or {}
            cost = e.get("cost")
            if cost and cost.get("amount") is not None:
                unit = cost.get("unit", "?")
                p["cost"][unit] = round(p["cost"].get(unit, 0.0) + float(cost["amount"]), 6)
            elif e.get("status") not in ("discarded_before_start",) and not e.get("free_of_cost"):
                p["cost_unknown"] += 1
            reported = e.get("reported") or {}
            stage = open_.get("stage") or e.get("stage")
            if stage and e.get("status") == "ok":
                # Only an evidenced executor counts for the model rule (DI-19).
                p["models"][stage] = reported.get("model") if e.get("evidenced") else None
        elif kind == "evidence" and p is not None:
            if e.get("evidence_kind") == "check_command":
                p["last_evidence"] = {
                    "commit": e.get("commit"),
                    "result": e.get("result"),
                    "marked": bool(e.get("marked")),
                }
        elif kind == "finding":
            finding = dict(e["finding"])
            p["findings"][finding["key_id"]] = finding
        elif kind == "finding_status":
            if e["key_id"] in p["findings"]:
                p["findings"][e["key_id"]]["status"] = e["status"]
        elif kind == "rework":
            p["failures"][e["check"]] = p["failures"].get(e["check"], 0) + 1
            p["rounds_total"] += 1
            p["rework"] = {
                "no": e["no"],
                "check": e["check"],
                "text": e.get("text", ""),
                "only_roles": e.get("only_roles"),
                "target": e.get("target"),
                "used_up": False,
            }
        elif kind == "state":
            p["state"] = e["state"]
            p["state_commit"] = e.get("commit")
        elif kind == "hold":
            p["waits"] = {
                "reason": e["reason"],
                "text": e.get("text", ""),
                "needs": e.get("needs", ""),
                "since": e["time"],
                "until": e.get("until"),
                "reminders": 0,
            }
        elif kind == "approval":
            state["approvals"] += 1
            if p is not None:
                p["waits"] = None
                if e.get("block_lift"):
                    p["blocked"] = None
                if e.get("rounds_reset"):
                    p["failures"] = {}
                for step in e.get("steps_give_up", []):
                    p["open_steps"].pop(step, None)
        elif kind == "partial_result":
            p["partial"] = {"file": e.get("file"), "missing": list(e.get("missing") or []), "time": e["time"]}
        elif kind == "reminder":
            if p is not None and p["waits"]:
                p["waits"]["reminders"] = int(p["waits"].get("reminders") or 0) + 1
        elif kind == "blocked":
            p["blocked"] = {"reason": e["reason"], "needs": e.get("needs", ""), "since": e["time"]}
        elif kind == "stop":
            state["stop"] = {"area": e.get("area"), "since": e["time"]}
        elif kind == "stop_lifted":
            state["stop"] = None
        elif kind == "budget_message":
            state["budget_messages"].setdefault(e["run"], []).append(e["tier"])
        elif kind == "pull_request":
            p["pull_request"] = {"url": e.get("url"), "draft": e.get("draft", True)}
        elif kind == "variants" and p is not None:
            chosen = next((v for v in e.get("variants") or [] if v.get("no") == e.get("chosen")), {})
            p["models"][e["stage"]] = chosen.get("model") if chosen.get("evidenced") else None
            p["variants"] = {"chosen": e.get("chosen"), "variants": e.get("variants") or []}
        elif kind == "ci_snapshot":
            p["ci"] = {k: e.get(k) for k in ("result", "red", "open", "reason")} | {"since": e["time"]}
        elif kind == "merge_observed":
            p["merged"] = True
        elif kind == "improvement":
            state["improvements"][e["key_id"]] = {
                "text": e["text"],
                "feature": e.get("feature"),
                "since": e["time"],
                "result": None,
            }
        elif kind == "improvement_result":
            if e["key_id"] in state["improvements"]:
                state["improvements"][e["key_id"]]["result"] = e["result"]
        elif kind == "target_result":
            state["target_results"].append({"release": e.get("release"), "result": e["result"]})
        elif kind == "guard_trial_run":
            state["guard_trial_run"] = {"time": e["time"], "hits": e.get("hits", {})}
    return state


def display(package: dict[str, Any], stage_types: dict[str, str] | None = None) -> str:
    """A state for display. Waiting and in review exclude each other (DI-02)."""
    if package.get("waits"):
        return "waits for you"
    if package.get("partial"):
        return "partly closed"
    if package.get("blocked"):
        return "blocked"
    if package.get("open_steps"):
        stage = next(iter(package["open_steps"].values())).get("stage")
        type_ = (stage_types or {}).get(stage or "", "")
        return "in review" if type_ in ("gate", "verdict") else "in progress"
    return package.get("state") or "open"


def age_text(since: str | None) -> str:
    """Age of a state in readable form, e.g. "3 days"."""
    if not since:
        return "age missing"
    seconds = int((now() - time_read(since)).total_seconds())
    if seconds < 3600:
        return f"{max(seconds // 60, 0)} min"
    if seconds < 86400:
        return f"{seconds // 3600} h"
    days = seconds // 86400
    return f"{days} day" if days == 1 else f"{days} days"


def wait_text(package: dict[str, Any]) -> str:
    waits = package.get("waits")
    if waits:
        reason = REASONS_TEXT.get(waits["reason"], waits["reason"])
        text = f"waits for you: {reason}"
        if waits.get("text"):
            text += f" ({waits['text']})"
        if waits.get("until"):
            text += f", free from {waits['until']}"
        text += f", since {age_text(waits.get('since'))}"
        from .notification import overdue

        if overdue(waits):
            text += ", overdue" + (f" ({waits['reminders']} reminder(s))" if waits.get("reminders") else "")
        return text
    blocked = package.get("blocked")
    if blocked:
        return (
            f"blocked: {blocked['reason']}, needs: {blocked.get('needs') or 'missing'}, "
            f"since {age_text(blocked.get('since'))}"
        )
    return ""
