"""Swarm: many identical assignments with different personas, counted by the code.

A stage of type ``swarm`` asks the same question to ``count`` personas,
say simulated buyers. The code deals out the personas with a fixed seed
(same seed, same personas), checks every answer against the expected
fields and counts. No model answers for a persona, and no number in the
result comes from a model: if an answer is missing or broken, it counts
as absent.

Personas file (JSON, in the project or in the playbook)::

    {"description": "Target customer: working people in the city who buy coffee at lunchtime",
     "features": {
        "income": ["low", "medium", "high"],
        "age": [{"value": "18-29", "weight": 2}, "30-49", "50+"],
        "objection": ["too expensive", "never heard of it", "too far away", "none"]}}

Fields of the stage::

    "fields": {"buys": "yes_no", "price_too_high": "numeric", "reason": "text"},
    "threshold": {"field": "buys", "share_at_least": 0.25}

Simulated personas are a fast, cheap way to find objections and weaknesses.
They are not customers: what counts is confirmed by a real test.

Idea taken from founder-skill (``founder-consumer/panel.py``, MIT, Copyright
(c) 2026 Jake Schincariol), rewritten.
"""

from __future__ import annotations

import json
import random
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

from .common import DirigentError, json_read

FIELD_KINDS = ("yes_no", "numeric", "text")
AT_MOST = 500
NOTICE = "Simulated personas find objections and weaknesses. They are not customers: what counts is confirmed by a real test."


def personas_load(stage_raw: dict[str, Any], project_path: Path, package_dir: Path) -> dict[str, Any]:
    spec = stage_raw.get("personas")
    if not spec:
        raise DirigentError(f"swarm {stage_raw.get('name')}: field personas missing")
    for base in (project_path, package_dir):
        path = (base / spec).resolve()
        try:
            path.relative_to(base.resolve())
        except ValueError as error:
            raise DirigentError(f"swarm: personas {spec!r} lies outside {base}") from error
        if path.is_file():
            data = json_read(path)
            if not isinstance(data, dict) or not isinstance(data.get("features"), dict) or not data["features"]:
                raise DirigentError(f"swarm: {spec} needs an object features with at least one feature")
            return data
    raise DirigentError(f"swarm: personas file {spec!r} missing (searched in the project and in the playbook)")


def _choose(chance: random.Random, values: list[Any]) -> str:
    weights, names = [], []
    for value in values:
        if isinstance(value, dict):
            names.append(str(value.get("value")))
            weights.append(float(value.get("weight", 1)))
        else:
            names.append(str(value))
            weights.append(1.0)
    return chance.choices(names, weights=weights, k=1)[0]


def personas_draw(data: dict[str, Any], count: int, seed: int) -> list[dict[str, Any]]:
    """Deals out ``count`` personas. Same seed, same personas."""
    if not 1 <= count <= AT_MOST:
        raise DirigentError(f"swarm: count must be between 1 and {AT_MOST}")
    chance = random.Random(seed)
    personas = []
    for number in range(1, count + 1):
        features = {name: _choose(chance, list(values)) for name, values in sorted(data["features"].items()) if values}
        personas.append({"key_id": f"P{number:03d}", "features": features})
    return personas


def extra_text(persona: dict[str, Any], description: str, question: str, fields: dict[str, str]) -> str:
    features = "\n".join(f"- {k}: {v}" for k, v in persona["features"].items())
    field_text = ", ".join(f"\"{k}\" ({'true/false' if a == 'yes_no' else 'number' if a == 'numeric' else 'text'})"
                         for k, a in fields.items())
    return (
        f"## Your persona {persona['key_id']}\n"
        + (f"{description}\n\n" if description else "")
        + f"You are exactly this one person and answer only for them:\n{features}\n\n"
        f"## Question\n{question}\n\n"
        f"## Answer format\nAt the end of your notes there is exactly one JSON block in ```json … ``` with the fields {field_text}. "
        "Answer honestly from the view of this person, even when the answer is unfavorable for the plan."
    )


def answer_verify(data: dict[str, Any] | None, fields: dict[str, str]) -> tuple[bool, str]:
    if data is None:
        return False, "no JSON block"
    for field, kind in fields.items():
        if field not in data:
            return False, f"field {field} missing"
        value = data[field]
        if kind == "yes_no" and not isinstance(value, bool):
            return False, f"field {field} must be true or false"
        if kind == "numeric" and (isinstance(value, bool) or not isinstance(value, (int, float))):
            return False, f"field {field} must be a number"
        if kind == "text" and not isinstance(value, str):
            return False, f"field {field} must be text"
    return True, ""


def tally(answers: dict[str, dict[str, Any] | None], fields: dict[str, str],
               personas: list[dict[str, Any]]) -> dict[str, Any]:
    """Counts only what is in valid answers. ``None`` means: absent."""
    valid = {k: a for k, a in answers.items() if a is not None}
    result: dict[str, Any] = {"count": len(personas), "answers": len(valid),
                                "absent": len(personas) - len(valid), "fields": {}}
    for field, kind in fields.items():
        values = [a[field] for a in valid.values() if field in a]
        if kind == "yes_no":
            yes = sum(1 for w in values if w is True)
            result["fields"][field] = {"yes": yes, "no": len(values) - yes,
                                        "share_yes": round(yes / len(values), 4) if values else None}
        elif kind == "numeric":
            numerics = [float(w) for w in values]
            result["fields"][field] = {
                "n": len(numerics),
                "median": round(statistics.median(numerics), 4) if numerics else None,
                "medium": round(statistics.fmean(numerics), 4) if numerics else None,
                "min": min(numerics) if numerics else None,
                "max": max(numerics) if numerics else None,
            }
        else:
            frequent = Counter(" ".join(str(w).lower().split())[:120] for w in values if str(w).strip())
            result["fields"][field] = {"n": len(values), "most_common": frequent.most_common(10)}
    # Yes share per feature value for the first yes/no field: who says yes, who says no.
    first = next((f for f, a in fields.items() if a == "yes_no"), None)
    if first:
        after: dict[str, dict[str, list[int]]] = {}
        for persona in personas:
            answer = valid.get(persona["key_id"])
            if not answer or not isinstance(answer.get(first), bool):
                continue
            for feature, value in persona["features"].items():
                cell = after.setdefault(feature, {}).setdefault(value, [0, 0])
                cell[0] += 1 if answer[first] else 0
                cell[1] += 1
        result["by_feature"] = {
            feature: {value: {"yes": z[0], "of": z[1]} for value, z in sorted(values.items())}
            for feature, values in sorted(after.items())
        }
    return result


def threshold_verify(tally: dict[str, Any], threshold: dict[str, Any] | None) -> tuple[bool | None, str]:
    """``None`` when no threshold is set or there are no valid answers."""
    if not threshold:
        return None, ""
    field = threshold.get("field")
    at_least = float(threshold.get("share_at_least", 0))
    spec = (tally["fields"].get(field) or {}).get("share_yes")
    if spec is None:
        return None, f"threshold for {field} cannot be checked: no valid answers"
    ok = spec >= at_least
    return ok, f"{field}: share yes {spec:.0%} {'≥' if ok else '<'} threshold {at_least:.0%}"


def report(package: str, stage: str, tally: dict[str, Any], threshold_text: str, seed: int) -> str:
    z = [f"# Swarm {stage} for {package}", "",
         f"{tally['answers']} of {tally['count']} personas answered validly "
         f"({tally['absent']} absent). Seed {seed}. The code counted all numbers from the answers.", ""]
    if threshold_text:
        z += [f"Threshold: {threshold_text}", ""]
    for field, values in tally["fields"].items():
        z.append(f"## {field}")
        if "share_yes" in values:
            share = "missing" if values["share_yes"] is None else f"{values['share_yes']:.0%}"
            z.append(f"- yes {values['yes']}, no {values['no']}, share yes {share}")
        elif "median" in values:
            z.append(f"- n {values['n']}, median {values['median']}, mean {values['medium']}, range {values['min']} to {values['max']}")
        else:
            z += [f"- {count}× {text}" for text, count in values["most_common"]] or ["- none"]
        z.append("")
    for feature, values in (tally.get("by_feature") or {}).items():
        z.append(f"## Yes by {feature}")
        z += [f"- {value}: {v['yes']} of {v['of']}" for value, v in values.items()]
        z.append("")
    z.append(NOTICE)
    return "\n".join(z) + "\n"


def as_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
