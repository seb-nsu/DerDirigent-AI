"""Retrospective with a measure.

First every open improvement gets a result from the journal
(effective, not effective, not checked). Then at most three new ones are added,
each with an observable feature. Plus proposals for the catalog from the
metrics; you decide, the Dirigent never switches anything itself.

Every improvement and every result is also written to ``lessons.jsonl``,
the shared format for lessons and improvements (DI-50). The retro also creates
lesson proposals from repeated context findings (DI-51).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import lessons
from .report import metrics, package_results, proposals
from .common import DirigentError

if TYPE_CHECKING:
    from .machine import Machine

METRICS = ("rounds_per_package", "first_time", "cost_per_accepted")
AT_MOST = 3


def feature_read(metric: str, comparison: str, limit: float) -> dict[str, Any]:
    if metric not in METRICS:
        raise DirigentError(f"metric must be one of {', '.join(METRICS)}")
    if comparison not in ("<=", ">="):
        raise DirigentError("comparison must be <= or >=")
    return {"metric": metric, "comparison": comparison, "limit": float(limit)}


def _value(events: list[dict[str, Any]], since: str, metric: str) -> float | None:
    later = [e for e in events if e["time"] >= since]
    results = {p: e for p, e in package_results(later).items() if e["accepted"] or e["done"]}
    if not results:
        return None
    if metric == "rounds_per_package":
        return sum(e["rounds"] for e in results.values()) / len(results)
    if metric == "first_time":
        accepted = [e for e in results.values() if e["accepted"]]
        return (sum(1 for e in accepted if e["acceptance_rounds"] == 0) / len(accepted)) if accepted else None
    lines = [z["cost_per_accepted"] for z in metrics(later) if z["cost_per_accepted"] is not None]
    return sum(lines) if lines else None


def open_verify(machine: "Machine") -> list[str]:
    events = machine.events()
    messages = []
    for key_id, v in machine.state()["improvements"].items():
        if v["result"]:
            continue
        feature = v.get("feature") or {}
        value = _value(events, v["since"], feature.get("metric", ""))
        if value is None:
            result = "not_checked"
        elif feature["comparison"] == "<=":
            result = "effective" if value <= feature["limit"] else "not_effective"
        else:
            result = "effective" if value >= feature["limit"] else "not_effective"
        if result != "not_checked":
            machine.e("improvement_result", key_id=key_id, result=result, value=value)
            _lesson_catch_up(machine, key_id, v, result, value)
        messages.append(f"{key_id} {v['text']}: {result}" + (f" (value {value:.2f})" if value is not None else ""))
    return messages


def new(machine: "Machine", text: str, feature: dict[str, Any]) -> str:
    improvements = machine.state()["improvements"]
    open_ = [k for k, v in improvements.items() if not v["result"]]
    if len(open_) >= AT_MOST:
        raise DirigentError(f"At most {AT_MOST} open improvements; check the old ones first")
    key_id = f"V-{len(improvements) + 1:02d}"
    machine.e("improvement", key_id=key_id, text=text, feature=feature)
    _lesson_catch_up(machine, key_id, {"text": text, "feature": feature}, "open", None)
    return key_id


def _feature_text(feature: dict[str, Any]) -> str:
    return f"{feature.get('metric')} {feature.get('comparison')} {feature.get('limit')}" if feature else ""


def _lesson_catch_up(machine: "Machine", key_id: str, v: dict[str, Any], status: str, value: float | None) -> None:
    """Mirrors an improvement into the shared format (DI-50)."""
    evidence = f"feature {_feature_text(v.get('feature') or {})}" + (f", value {value:.2f}" if value is not None else "")
    if key_id in lessons.snapshot(machine.project):
        lessons.status_set(machine.project, key_id, status, evidence)
    else:
        lessons.new(machine.project, v.get("text", ""), occasion="Retrospective", evidence=evidence, status=status,
                      source="retro", kind="improvement", key_id=key_id)


def context_proposals(machine: "Machine") -> list[str]:
    new_created = lessons.context_proposals(machine.project, machine.state())
    return [f"{e['id']} (proposal): {e['occasion']}" for e in new_created]


def due(machine: "Machine") -> bool:
    events = machine.events()
    last = max((e["time"] for e in events if e["kind"] in ("improvement", "improvement_result")), default="")
    accepted = sum(1 for e in package_results([e for e in events if e["time"] >= last]).values() if e["accepted"])
    return accepted >= int(machine.settings.get("retro_after_packages", 5))


def catalog_proposals(machine: "Machine") -> list[str]:
    lines = metrics(machine.events(), machine.budget().unit)
    minimum_count = int(machine.settings.get("metrics_minimum_count", 10))
    texts = proposals(lines, minimum_count)
    return texts or [f"no proposals (too little data: minimum count {minimum_count} per cell)"]
