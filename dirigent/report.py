"""Daily report, metrics, forecast and cost comparison. The code fills in the numbers,
not a model. Missing values show as missing, never as 0."""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from . import ci
from .executor.contract import amount_from_quantities
from .budget import Budget
from .common import now, time_read, time_text
from .catalog import TIERS, Catalog
from .state import STATES, REASONS_TEXT, display, wait_text

if TYPE_CHECKING:
    from .machine import Machine

MISSING = "missing"


def _money(amount: float | None, unit: str = "USD") -> str:
    return MISSING if amount is None else f"{amount:.2f} {unit}"


# --- Metrics --------------------------------------------------------------------


def steps(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Joins started and finished steps into one line per step."""
    start: dict[str, dict[str, Any]] = {}
    lines = []
    for e in events:
        if e["kind"] == "step_started":
            start[e["step"]] = e
        elif e["kind"] == "step_finished" and e["step"] in start:
            s = start.pop(e["step"])
            lines.append({**s, "status": e.get("status"), "cost": e.get("cost"), "quantities": e.get("quantities"),
                           "end": e["time"], "reported": e.get("reported")})
    return lines


def package_results(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    packages: dict[str, dict[str, Any]] = defaultdict(lambda: {"rounds": 0, "acceptance_rounds": 0, "accepted": None,
                                                              "done": None, "size": None, "risk": None})
    for e in events:
        pid = e.get("package")
        if not pid:
            continue
        p = packages[pid]
        if e["kind"] == "rework":
            p["rounds"] += 1
            if e.get("check") == "acceptance":
                p["acceptance_rounds"] += 1
        elif e["kind"] == "state" and e["state"] == "accepted" and not p["accepted"]:
            p["accepted"] = e["time"]
        elif e["kind"] == "state" and e["state"] == "done" and not p["done"]:
            p["done"] = e["time"]
        elif e["kind"] == "run_started":
            p["size"] = e.get("size") or p["size"]
            p["risk"] = e.get("risk") or p["risk"]
    return dict(packages)


def metrics(events: list[dict[str, Any]], unit: str = "USD") -> list[dict[str, Any]]:
    """Per stage, tier and size class: packages, rounds per package, share accepted
    the first time, cost per accepted package."""
    results = package_results(events)
    cells: dict[tuple[str, str, str], dict[str, Any]] = {}
    for s in steps(events):
        keys = (s.get("stage") or "?", s.get("tier") or "?", s.get("size") or "unknown")
        cell = cells.setdefault(keys, {"packages": set(), "cost": defaultdict(float), "unknown": set()})
        cell["packages"].add(s["package"])
        cost = s.get("cost") or {}
        if cost.get("amount") is None:
            cell["unknown"].add(s["package"])
        elif cost.get("unit", "USD") == unit:
            cell["cost"][s["package"]] += float(cost["amount"])
    lines = []
    for (stage, tier, size), cell in sorted(cells.items()):
        packages = sorted(cell["packages"])
        accepted = [p for p in packages if results.get(p, {}).get("accepted")]
        first_time = [p for p in accepted if results[p]["acceptance_rounds"] == 0]
        known = [p for p in accepted if p not in cell["unknown"]]
        lines.append({
            "stage": stage, "tier": tier, "size": size, "packages": len(packages),
            "rounds_per_package": round(sum(results.get(p, {}).get("rounds", 0) for p in packages) / len(packages), 2),
            "first_time": round(len(first_time) / len(accepted), 2) if accepted else None,
            "cost_per_accepted": round(sum(cell["cost"][p] for p in known) / len(known), 4) if known else None,
        })
    return lines


def proposals(lines: list[dict[str, Any]], minimum_count: int) -> list[str]:
    """Proposals for the catalog from a minimum number per cell; you decide."""
    texts = []
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for line in lines:
        groups[(line["stage"], line["size"])].append(line)
    for (stage, size), listing in sorted(groups.items()):
        valid = [z for z in listing if z["packages"] >= minimum_count and z["tier"] in TIERS]
        if len(valid) < 2:
            continue
        valid.sort(key=lambda z: TIERS.index(z["tier"]))
        for cheaper, expensive in zip(valid, valid[1:]):
            if None in (cheaper["first_time"], expensive["first_time"], cheaper["cost_per_accepted"], expensive["cost_per_accepted"]):
                continue
            if cheaper["first_time"] >= expensive["first_time"] and cheaper["cost_per_accepted"] < expensive["cost_per_accepted"]:
                share = cheaper["cost_per_accepted"] / expensive["cost_per_accepted"]
                texts.append(
                    f"{stage} at size {size}: {cheaper['tier']} with the same or a better rate "
                    f"({cheaper['first_time']:.0%} against {expensive['first_time']:.0%}) at {share:.0%} of the cost of {expensive['tier']} "
                    f"({cheaper['packages']} and {expensive['packages']} packages)."
                )
    return texts


# --- Prognose (DI-04) ------------------------------------------------------------


def forecast(events: list[dict[str, Any]], open_: int, minimum_count: int, weeks: int = 4) -> str:
    done_times = sorted(p["done"] for p in package_results(events).values() if p["done"])
    if len(done_times) < minimum_count:
        return f"too little data for a forecast ({len(done_times)} of at least {minimum_count} completed packages)"
    if open_ <= 0:
        return "no open packages"
    today = now()
    guess = []
    for week in range(weeks):
        end = today - timedelta(days=7 * week)
        begin = end - timedelta(days=7)
        guess.append(sum(1 for z in done_times if begin < time_read(z) <= end))
    positive = [r for r in guess if r > 0]
    if not positive:
        return f"nothing completed in the last {weeks} weeks: no forecast"
    early = today + timedelta(weeks=open_ / max(positive))
    late = today + timedelta(weeks=open_ / min(positive))
    return (f"{open_} open packages: done between {early.date().isoformat()} and {late.date().isoformat()} "
            f"(throughput of the last {weeks} weeks: {', '.join(map(str, reversed(guess)))} packages per week; computed by the code)")


# --- Comparison with a single tier (DI-08) ---------------------------------------


def comparison_single_tier(events: list[dict[str, Any]], catalog: Catalog, since: str | None = None) -> list[str]:
    lines = [s for s in steps(events) if (not since or s["time"] >= since) and s.get("status") == "ok"]
    if not lines:
        return ["comparison not computable: no steps in the period"]
    texts = []
    per_provider: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in lines:
        per_provider[s.get("provider") or "unknown"].append(s)
    for provider, listing in sorted(per_provider.items()):
        entries = [e for e in catalog.entries if e.provider == provider and e.prices]
        if not entries or any(not s.get("quantities") for s in listing):
            texts.append(f"{provider}: comparison not computable (quantities or prices missing)")
            continue
        cheap = min(entries, key=lambda e: TIERS.index(e.tier))
        strong = max(entries, key=lambda e: TIERS.index(e.tier))
        units = {e.prices.get("unit", "USD") for e in entries}
        if len(units) > 1:
            texts.append(f"{provider}: comparison not computable (prices in different units)")
            continue

        def cost(entry) -> float:
            return sum(amount_from_quantities(s["quantities"], entry.prices) or 0.0 for s in listing)

        actual = [s.get("cost") for s in listing]
        if any(not k or k.get("amount") is None for k in actual):
            texts.append(f"{provider}: comparison not computable (actual costs missing)")
            continue
        unit = units.pop()
        total = sum(float(k["amount"]) for k in actual)
        texts.append(
            f"{provider}: actual {total:.2f} {unit}; {cheap.tier} ({cheap.name}) throughout would be "
            f"{cost(cheap):.2f} {unit}, {strong.tier} ({strong.name}) throughout {cost(strong):.2f} {unit}. "
            f"Estimate with the logged quantities and the price date {catalog.price_date or MISSING}; other models "
            "produce other quantities and repetitions. The comparison says nothing about the quality of the results."
        )
    return texts


def token_line(listing: list[dict[str, Any]]) -> str:
    """Tokens in the period and which part of the input came from the cache (DI-43)."""
    quantities = [s["quantities"] for s in listing if s.get("quantities")]
    if not quantities:
        return ""
    input_ = sum(m.get("input", 0) for m in quantities)
    output = sum(m.get("output", 0) for m in quantities)
    text = f"Tokens: {input_:,} input, {output:,} output"
    with_cache = [m for m in quantities if "cache_read" in m]
    if with_cache:
        total = sum(m.get("input", 0) for m in with_cache)
        read = sum(m.get("cache_read", 0) for m in with_cache)
        if total:
            text += f"; {read / total:.0%} of the input read from the cache"
    return text


def cost_per_accepted(events: list[dict[str, Any]], unit: str) -> str:
    results = package_results(events)
    accepted = {p for p, e in results.items() if e["accepted"]}
    if not accepted:
        return "no package accepted yet"
    totals: dict[str, float] = defaultdict(float)
    unknown: set[str] = set()
    for s in steps(events):
        if s["package"] not in accepted:
            continue
        cost = s.get("cost") or {}
        if cost.get("amount") is None:
            unknown.add(s["package"])
        elif cost.get("unit", "USD") == unit:
            totals[s["package"]] += float(cost["amount"])
    known = [p for p in accepted if p not in unknown]
    if not known:
        return "Cost per accepted package: missing (costs unknown)"
    text = f"Cost per accepted package: {sum(totals[p] for p in known) / len(known):.2f} {unit} ({len(known)} packages)"
    if unknown:
        text += f"; {len(unknown)} package(s) with unknown costs not included"
    return text


# --- Daily report -----------------------------------------------------------------


def daily_report(machine: "Machine", since: str | None = None) -> str:
    project = machine.project
    events = machine.events()
    state = machine.state()
    since = since or time_text(now().replace(hour=0, minute=0, second=0))
    today = [e for e in events if e["time"] >= since]
    b = Budget(project.budget, events)
    lines = [f"# Daily report {project.name}", "", f"Period from {since}. All numbers from the journal, filled in by the code.", ""]

    lines.append("## States reached")
    reached = [e for e in today if e["kind"] == "state"]
    if reached:
        for e in reached:
            lines.append(f"- {e['package']}: {e['state']}")
    else:
        lines.append("- none")

    lines += ["", "## Rejected and reworked"]
    rework = [e for e in today if e["kind"] == "rework"]
    if rework:
        for e in rework:
            lines.append(f"- {e['package']}: {e['check']} failed, round {e['round']}")
    else:
        lines.append("- none")
    runs = [e for e in events if e["kind"] == "run_finished"]
    packages_with_rounds = [p for p in state["packages"].values() if p["runs"]]
    if packages_with_rounds:
        quote = sum(p["rounds_total"] for p in packages_with_rounds) / len(packages_with_rounds)
        lines.append(f"- Rework rate overall: {quote:.2f} rounds per package")

    lines += ["", "## Waiting for you"]
    waiting = [(pid, p) for pid, p in state["packages"].items() if p["waits"] or p["blocked"]]
    lines += [f"- {pid}: {wait_text(p)}" for pid, p in waiting] or ["- nothing"]

    lines += ["", "## Causes of the findings"]
    from .findings import causes

    all_findings = [b for p in state["packages"].values() for b in p["findings"].values() if b.get("role") != "dirigent"]
    numeric = causes(all_findings)
    if all_findings:
        lines.append(f"- context missing: {numeric['context']}, verdict was wrong: {numeric['verdict']}, without cause: {numeric['without']}")
        if numeric["context"] >= 3 and numeric["context"] > numeric["verdict"]:
            lines.append("- Proposal for the retro: mostly the assignments lacked something. Add criteria, role texts or "
                          "files to hand over before you choose a stronger tier.")
        elif numeric["verdict"] >= 3 and numeric["verdict"] > numeric["context"]:
            lines.append("- Proposal for the retro: mostly the information was there and the work was still wrong. "
                          "Check the tier or executor of the affected stage.")
    else:
        lines.append("- no findings")
    part = [p for p in state["packages"].values() if p.get("partial")]
    if part:
        lines += ["", "## Partly completed"] + [f"- {p['id']}: {p['partial'].get('file')}" for p in part]

    lines += ["", "## Not tested"]
    not_ = [pid for pid, p in state["packages"].items() if p["runs"] and not p["last_evidence"]]
    lines += [f"- {pid}: not tested" for pid in not_] or ["- all packages that ran have evidence"]

    lines += ["", "## Costs"]
    snapshot = b.snapshot(since=since)
    lines.append(f"- in the period: {snapshot.total:.2f} {b.unit} over {snapshot.steps} steps")
    if snapshot.unknown:
        lines.append(f"- {snapshot.unknown} step(s) with unknown costs: total incomplete")
    for unit, amount in snapshot.foreign.items():
        lines.append(f"- kept separately: {amount:.2f} {unit} (not added)")
    for run, tiers in state["budget_messages"].items():
        lines.append(f"- run {run}: budget levels {', '.join(f'{s} %' for s in tiers)} reached")
    lines.append(f"- month: {b.month_forecast()}")
    tokens = token_line([s for s in steps(events) if s["time"] >= since])
    if tokens:
        lines.append(f"- {tokens}")
    lines.append(f"- {cost_per_accepted(events, b.unit)}")
    lines += [f"- {t}" for t in comparison_single_tier(events, machine.catalog, since)]

    lines += ["", "## Scope"]
    scope = state.get("scope")
    if scope:
        lines.append(f"- release {scope.get('release') or MISSING}, target: {scope.get('target') or MISSING}")
        lines.append(f"- baseline {len(scope['baseline'])} packages, now {len(scope['current'])} packages, "
                      f"{len(scope['changes'])} change(s)")
        for change in scope["changes"]:
            lines.append(f"  - {change['time'][:10]} {change['change']}: {change.get('reason') or MISSING}")
    else:
        lines.append("- scope not fixed yet (dirigent scope)")

    lines += ["", "## Forecast"]
    all_ = machine.packages()
    open_ids = (scope or {}).get("current") or [p.id for p in all_]
    open_ = sum(1 for pid in open_ids if (state["packages"].get(pid) or {}).get("state") not in STATES[1:])
    lines.append("- " + forecast(events, open_, int(project.settings.get("forecast_minimum_count", 5))))

    lines += ["", "## Chosen tiers"]
    chosen = [e for e in today if e["kind"] == "step_started" and e.get("tier_reason")]
    seen = set()
    for e in chosen:
        keys = (e["package"], e["stage"], e["role"], e["tier_reason"])
        if keys in seen:
            continue
        seen.add(keys)
        lines.append(f"- {e['package']} {e['stage']}/{e['role']}: {e['tier_reason']}")
    if not chosen:
        lines.append("- no steps")
    lines += ["", f"Runs overall: {len(runs)}."]
    return "\n".join(lines) + "\n"


def status_lines(machine: "Machine") -> list[str]:
    """Short status of a project. What needs your attention is at the top (DI-02)."""
    state = machine.state()
    types = machine.flow.stage_types
    lines = [f"{machine.project.name}:"]
    if state["stop"]:
        lines.append(f"  EMERGENCY STOP since {state['stop']['since']}")
    waiting = sorted(((pid, p) for pid, p in state["packages"].items() if p["waits"]), key=lambda x: x[1]["waits"]["since"])
    for pid, p in waiting:
        ci_part = f"; {ci.text(p['ci'])}" if p["ci"] and p["waits"]["reason"] == "merge" else ""
        lines.append(f"  ! {pid}: {wait_text(p)}; needs: {p['waits'].get('needs') or MISSING}{ci_part}")
    for pid, p in state["packages"].items():
        if p["blocked"] and not p["waits"]:
            lines.append(f"  ! {pid}: {wait_text(p)}")
    for pid, p in state["packages"].items():
        if not p["waits"] and not p["blocked"] and p["open_steps"]:
            lines.append(f"  > {pid}: {display(p, types)} ({p['stage']})")
    try:
        next_ = machine.pull()
    except Exception as error:  # noqa: BLE001
        next_ = None
        lines.append(f"  backlog not readable: {error}")
    lines.append(f"  next package: {next_.id + ' – ' + next_.story if next_ else 'none ready to start'}")
    return lines


__all__ = ["daily_report", "metrics", "proposals", "forecast", "comparison_single_tier", "status_lines", "REASONS_TEXT"]
