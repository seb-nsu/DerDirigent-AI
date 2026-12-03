"""Verdict on the numbers of a business idea, computed by code.

Reads ``numbers.json`` (and, if present, the tally of a swarm) and
gives one of three verdicts:

- ``profitable`` (exit code 0): unit contribution positive, month in profit,
  startup costs back within the target time, simulated buyers pay the price.
- ``not_yet`` (exit code 1): at least one of these conditions is missing.
- ``incomplete`` (exit code 2): required values are missing or not numbers.
  Missing values are no verdict on the idea.

No model computes here. The script needs only the standard library and
therefore also runs without an installed Dirigent::

    python business.py docs/idea/numbers.json --panel docs/idea/panel.json --output docs/idea

``numbers.json``::

    {"price": 4.5, "variable_cost": 1.4, "fixed_costs_month": 6000, "units_month": 2600,
     "startup_costs": 25000, "acquisition_per_customer": 8, "new_customers_month": 120,
     "target_payback_months": 24, "currency": "EUR"}

Idea taken from founder-skill (``founder-numbers``, MIT, Copyright (c) 2026
Jake Schincariol), rewritten.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

PROFITABLE, STILL_NOT, INCOMPLETE = "profitable", "not_yet", "incomplete"
CODES = {PROFITABLE: 0, STILL_NOT: 1, INCOMPLETE: 2}
REQUIRED = ("price", "variable_cost", "fixed_costs_month", "units_month")
OPTIONAL = ("startup_costs", "acquisition_per_customer", "new_customers_month", "target_payback_months")
NOTICE = ("The numbers are assumptions, not measurements. A simulated panel does not replace a customer: "
           "what counts is confirmed by a real test.")


def _numeric(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        return None
    return float(value)


def compute(numerics: dict[str, Any], panel: dict[str, Any] | None = None, price_field: str = "max_price",
            buy_field: str = "buys") -> dict[str, Any]:
    missing = [f for f in REQUIRED if _numeric(numerics.get(f)) is None]
    missing += [f for f in OPTIONAL if f in numerics and _numeric(numerics.get(f)) is None]
    if missing:
        return {"verdict": INCOMPLETE, "missing": missing, "reasons": [f"value missing or not a number: {f}" for f in missing]}
    w = {f: _numeric(numerics.get(f)) for f in REQUIRED + OPTIONAL}
    price, variable, fix, units = w["price"], w["variable_cost"], w["fixed_costs_month"], w["units_month"]
    acquisition = (w["acquisition_per_customer"] or 0.0) * (w["new_customers_month"] or 0.0)
    contribution = price - variable
    gain = contribution * units - fix - acquisition
    target = w["target_payback_months"] or 24.0
    attempt = w["startup_costs"] or 0.0
    result: dict[str, Any] = {
        "unit_contribution": round(contribution, 4),
        "margin": round(contribution / price, 4) if price else None,
        "profit_month": round(gain, 2),
        "break_even_units": math.ceil((fix + acquisition) / contribution) if contribution > 0 else None,
        "payback_months": round(attempt / gain, 1) if gain > 0 and attempt else (0.0 if gain > 0 else None),
        "target_payback_months": target,
        "currency": str(numerics.get("currency") or ""),
    }
    reasons = []
    if contribution <= 0:
        reasons.append(f"unit contribution {contribution:.2f} is not positive: every unit costs more than it brings in")
    if gain <= 0:
        reasons.append(f"month in the red ({gain:.2f}); break-even at {result['break_even_units'] or 'never'} units "
                       f"instead of the planned {units:.0f}")
    elif result["payback_months"] and result["payback_months"] > target:
        reasons.append(f"startup costs back only after {result['payback_months']} months (target {target:.0f})")
    if panel:
        fields = panel.get("fields") or {}
        median = (fields.get(price_field) or {}).get("median")
        share = (fields.get(buy_field) or {}).get("share_yes")
        result["panel"] = {"answers": panel.get("answers"), "count": panel.get("count"),
                             "median_max_price": median, "share_buys": share}
        if median is not None and median < price:
            reasons.append(f"simulated buyers pay a median of {median}, the price is {price}")
    result["verdict"] = PROFITABLE if not reasons else STILL_NOT
    result["reasons"] = reasons
    return result


def report(e: dict[str, Any]) -> str:
    z = [f"# Verdict of the numbers: {e['verdict']}", ""]
    if e["verdict"] == INCOMPLETE:
        z += ["Values are missing; that says nothing about the idea.", ""] + [f"- {g}" for g in e["reasons"]]
    else:
        wz = f" {e['currency']}" if e.get("currency") else ""
        z += [f"- Unit contribution: {e['unit_contribution']}{wz} (margin {e['margin']:.0%})" if e.get("margin") is not None
              else f"- Unit contribution: {e['unit_contribution']}{wz}",
              f"- Profit per month: {e['profit_month']}{wz}",
              f"- Break-even: {e['break_even_units'] if e['break_even_units'] is not None else 'never'} units per month",
              f"- Startup costs back after: {e['payback_months'] if e['payback_months'] is not None else 'never'} months "
              f"(target {e['target_payback_months']:.0f})"]
        if e.get("panel"):
            p = e["panel"]
            z.append(f"- Panel: {p['answers']} of {p['count']} valid, median maximum price {p['median_max_price']}, "
                     f"share that buys {p['share_buys']}")
        if e["reasons"]:
            z += ["", "## Why not yet"] + [f"- {g}" for g in e["reasons"]]
    z += ["", NOTICE]
    return "\n".join(z) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verdict on the numbers of a business idea")
    parser.add_argument("numbers")
    parser.add_argument("--panel")
    parser.add_argument("--output", help="folder for verdict.md and verdict.json")
    parser.add_argument("--price_field", default="max_price")
    parser.add_argument("--buy_field", default="buys")
    a = parser.parse_args(argv)
    path = Path(a.numbers)
    try:
        numerics = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(numerics, dict):
            raise ValueError("not an object")
    except (OSError, ValueError) as error:
        result = {"verdict": INCOMPLETE, "missing": [str(path)], "reasons": [f"{path} not readable: {error}"]}
    else:
        panel = None
        if a.panel and Path(a.panel).is_file():
            try:
                panel = json.loads(Path(a.panel).read_text(encoding="utf-8"))
            except ValueError:
                panel = None
        result = compute(numerics, panel, a.price_field, a.buy_field)
    text = report(result)
    if a.output:
        target = Path(a.output)
        target.mkdir(parents=True, exist_ok=True)
        (target / "verdict.md").write_text(text, encoding="utf-8")
        (target / "verdict.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(text)
    return CODES[result["verdict"]]


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
