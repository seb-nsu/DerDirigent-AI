"""Best-of-N: several implementations, the code chooses (DI-76).

For packages from a given risk on, the Dirigent creates several variants in the work stage from
the same snapshot, each with a different model. The check command runs for each variant; the choice
is made without a model: green before red, then the smallest diff, then the earlier variant. The
other variants are kept under ``refs/dirigent/variants/<package>/V<n>``.

Project file::

    "variants": {"count": 2, "from_risk": "high", "stage": "implementation"}
"""

from __future__ import annotations

from typing import Any

RISKS = ("low", "medium", "high")


def count(settings: dict[str, Any], stage: str, risk: str | None) -> int:
    """How many variants this stage creates for this package; 0 means off."""
    spec = settings.get("variants")
    if not isinstance(spec, dict) or stage != spec.get("stage", "implementation"):
        return 0
    from_ = spec.get("from_risk", "high")
    if from_ in RISKS and (risk not in RISKS or RISKS.index(risk) < RISKS.index(from_)):
        return 0
    return max(2, min(int(spec.get("count", 2)), 5))


def choose(variants: list[dict[str, Any]]) -> int:
    """Number of the chosen variant: green before red, then the smallest diff, then the earlier one."""
    return min(variants, key=lambda v: (not v["green"], v["lines"], v["no"]))["no"]


def ref(package_id: str, no: int) -> str:
    return f"refs/dirigent/variants/{package_id}/V{no}"


def text(variants: list[dict[str, Any]]) -> list[str]:
    return [f"- V{v['no']}: {'green' if v['green'] else 'red'}, {v['lines']} changed lines, "
            f"model {v.get('model') or v.get('entry') or '?'}, {v['ref']}" for v in variants]
