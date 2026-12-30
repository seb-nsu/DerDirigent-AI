"""Budget per run, threshold messages, loop brake and reservation (DI-07, DI-18).

The budget lives in the Dirigent's folder, not in the repository. Counting rules:
- every threshold (50, 75, 90, 100 percent) is reported once,
- an invalid budget counts as no budget with a message, never as 0,
- unknown cost makes the budget uncheckable, never 0,
- amounts in different units are never added,
- every step counts once (step id).
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from .common import now, json_read, json_write, lock, time_read, time_text

TIERS = (50, 75, 90, 100)


def amount_read(value: Any) -> tuple[float | None, str | None]:
    if value is None:
        return None, None
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None, f"invalid budget {value!r}: counts as no budget"
    if amount <= 0 or amount != amount:
        return None, f"invalid budget {value!r}: counts as no budget"
    return amount, None


@dataclass
class Snapshot:
    total: float = 0.0
    unit: str = "USD"
    unknown: int = 0
    foreign: dict[str, float] = field(default_factory=dict)
    steps: int = 0

    @property
    def checkable(self) -> bool:
        return self.unknown == 0 and not self.foreign


class Budget:
    def __init__(self, spec: dict[str, Any], events: list[dict[str, Any]], reservation_file=None):
        self.unit = spec.get("unit", "USD")
        self.run_amount, message_run = amount_read(spec.get("run"))
        self.month_amount, message_month = amount_read(spec.get("month"))
        self.messages = [m for m in (message_run, message_month) if m]
        self.events = events
        self.reservation_file = reservation_file

    # Snapshot ----------------------------------------------------------------

    def _finished(self, run: str | None = None, runs: set[str] | None = None) -> list[dict[str, Any]]:
        seen: set[str] = set()
        listing = []
        for e in self.events:
            if e["kind"] != "step_finished" or e["step"] in seen:
                continue
            if run is not None and e.get("run") != run:
                continue
            if runs is not None and e.get("run") not in runs:
                continue
            seen.add(e["step"])
            listing.append(e)
        return listing

    def snapshot(self, run: str | None = None, since: str | None = None, runs: set[str] | None = None) -> Snapshot:
        snapshot = Snapshot(unit=self.unit)
        for e in self._finished(run, runs):
            if since and e["time"] < since:
                continue
            if e.get("free_of_cost"):
                continue
            snapshot.steps += 1
            cost = e.get("cost")
            if not cost or cost.get("amount") is None:
                snapshot.unknown += 1
            elif cost.get("unit", "USD") == self.unit:
                snapshot.total = round(snapshot.total + float(cost["amount"]), 6)
            else:
                unit = cost.get("unit", "?")
                snapshot.foreign[unit] = round(snapshot.foreign.get(unit, 0.0) + float(cost["amount"]), 6)
        return snapshot

    def new_tiers(self, run: str) -> list[int]:
        if self.run_amount is None:
            return []
        snapshot = self.snapshot(run)
        percent = snapshot.total / self.run_amount * 100
        reported = {e["tier"] for e in self.events if e["kind"] == "budget_message" and e.get("run") == run}
        return [s for s in TIERS if percent >= s and s not in reported]

    def reached(self, run: str) -> bool:
        return self.run_amount is not None and self.snapshot(run).total >= self.run_amount

    # Estimate, reservation, loop brake ---------------------------------------

    def cost_the_stage(self, stage: str) -> list[float]:
        values = []
        for e in self._finished():
            cost = e.get("cost") or {}
            if e.get("stage") == stage and cost.get("amount") is not None and cost.get("unit", "USD") == self.unit:
                values.append(float(cost["amount"]))
        return values

    def projection(self, stage: str, catalog_value: float | None) -> float | None:
        values = self.cost_the_stage(stage)
        if values:
            return float(statistics.median(values))
        return catalog_value

    def reservations(self) -> dict[str, dict[str, Any]]:
        if self.reservation_file is None:
            return {}
        data = json_read(self.reservation_file, {}) or {}
        now_text = time_text()
        valid = {k: v for k, v in data.items() if v.get("until", "") > now_text}
        if len(valid) != len(data):
            json_write(self.reservation_file, valid)
        return valid

    def may_start(self, run: str, projection: float | None) -> tuple[bool, str]:
        snapshot = self.snapshot(run)
        if snapshot.unknown:
            return False, f"{snapshot.unknown} step(s) without known cost: budget not checkable"
        if self.run_amount is None:
            return True, "no budget set"
        if snapshot.foreign:
            return False, "cost in a different unit: budget not checkable"
        reserved = sum(float(r["amount"]) for r in self.reservations().values())
        rest = self.run_amount - snapshot.total - reserved
        if rest <= 0:
            return False, "budget reached"
        if projection is not None and projection > rest:
            return False, f"estimate {projection:.2f} does not fit into the remaining budget {rest:.2f}"
        return True, ""

    def reserve(self, step: str, amount: float | None, seconds: int = 7200) -> None:
        if self.reservation_file is None or amount is None:
            return
        with lock(self.reservation_file.with_name(".reservations.lock")):
            data = self.reservations()
            data[step] = {"amount": amount, "until": time_text(now() + timedelta(seconds=seconds))}
            json_write(self.reservation_file, data)

    def approve(self, step: str) -> None:
        if self.reservation_file is None:
            return
        with lock(self.reservation_file.with_name(".reservations.lock")):
            data = self.reservations()
            if data.pop(step, None) is not None:
                json_write(self.reservation_file, data)

    def loop_brake(self, stage: str, amount: float | None, factor: float) -> bool:
        """A step that reaches a multiple of its stage's usual usage
        halts. Needs at least three earlier values."""
        if amount is None:
            return False
        values = self.cost_the_stage(stage)[:-1]
        if len(values) < 3:
            return False
        usual = statistics.median(values)
        return usual > 0 and amount >= factor * usual

    # Forecast ----------------------------------------------------------------

    def month_forecast(self, days: int = 7) -> str:
        if self.month_amount is None:
            return "no monthly budget set"
        begin = now() - timedelta(days=days)
        snapshot = self.snapshot(since=time_text(begin))
        month_begin = now().replace(day=1, hour=0, minute=0, second=0)
        in_month = self.snapshot(since=time_text(month_begin))
        if not snapshot.checkable or not in_month.checkable:
            return "forecast not possible: cost unknown or in a different unit"
        rate = snapshot.total / days
        rest = self.month_amount - in_month.total
        if rest <= 0:
            return f"monthly budget {self.month_amount:.2f} {self.unit} is reached ({in_month.total:.2f})"
        if rate <= 0:
            return f"no usage in the last {days} days; at the same rate the monthly budget will not be reached"
        date = now() + timedelta(days=rest / rate)
        return (
            f"At the same rate as in the last {days} days ({rate:.2f} {self.unit}/day) the "
            f"monthly budget of {self.month_amount:.2f} {self.unit} would be reached on {date.date().isoformat()} "
            f"(assumption: same rate)."
        )


def run_begin(events: list[dict[str, Any]], run: str) -> str | None:
    for e in events:
        if e["kind"] == "run_started" and e["run"] == run:
            return e["time"]
    return None


def time_since(text: str) -> float:
    return (now() - time_read(text)).total_seconds()
