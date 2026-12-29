"""Catalog: tiers and entries (executor, model, provider, prices) and the
choice of the tier by fixed rules, without a model.

Order of the choice (concept, section "Choice of the tier"):
1. base value from the catalog for stage and role,
2. size and risk of the package raise or lower it,
3. escalation after the second unsuccessful round of the same check,
4. limits: at most ``strong``, provider approved for the project,
   acceptance never on the model of the implementation.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import legacy
from .common import DirigentError, json_read

TIERS = ["cheap", "standard", "strong"]
STANDARD_CATALOG = Path(__file__).parent / "catalog" / "catalog.json"


@dataclass
class Entry:
    name: str
    tier: str
    executor: str
    model: str | None = None
    provider: str | None = None
    prices: dict[str, Any] | None = None
    projection_per_step: float | None = None
    projects: list[str] = field(default_factory=lambda: ["*"])
    private_allowed: bool = False
    comparison: str | None = None
    think: bool = False
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Entry":
        known = {k: data[k] for k in cls.__dataclass_fields__ if k in data and k != "raw"}
        if "name" not in known:
            known["name"] = f"{data.get('executor')}:{data.get('model') or 'standard'}"
        return cls(**known, raw=dict(data))

    def allowed_for(self, project: str, private: bool) -> bool:
        explicit = project in self.projects
        if private:
            return explicit or self.private_allowed
        return explicit or "*" in self.projects


@dataclass
class Catalog:
    version: str
    price_date: str | None
    base_values: dict[str, str]
    executor: dict[str, dict[str, Any]]
    entries: list[Entry]
    path: Path | None = None

    @classmethod
    def load(cls, path: Path | None = None) -> "Catalog":
        path = Path(path) if path else STANDARD_CATALOG
        data = legacy.translate(json_read(path))
        if not isinstance(data, dict):
            raise DirigentError(f"Catalog {path} is missing or empty")
        entries = [Entry.from_dict(e) for e in data.get("entries", [])]
        for entry in entries:
            if entry.tier not in TIERS:
                raise DirigentError(f"Catalog entry {entry.name}: unknown tier {entry.tier!r}")
        base_values = dict(data.get("base_values", {}))
        for stage, tier in base_values.items():
            if tier not in TIERS:
                raise DirigentError(f"Base value for {stage}: unknown tier {tier!r}")
        return cls(
            version=str(data.get("version", "1")),
            price_date=data.get("price_date"),
            base_values=base_values,
            executor=dict(data.get("executor", {})),
            entries=entries,
            path=path,
        )

    def base_value(self, stage: str, role: str | None = None) -> str:
        if role and f"{stage}.{role}" in self.base_values:
            return self.base_values[f"{stage}.{role}"]
        return self.base_values.get(stage) or self.base_values.get("*") or "standard"

    def environment(self, executor: str) -> list[str]:
        return list(self.executor.get(executor, {}).get("environment", []))

    def price(self, provider: str | None, model: str | None) -> dict[str, Any] | None:
        for entry in self.entries:
            if entry.model == model and (provider is None or entry.provider == provider) and entry.prices:
                return entry.prices
        return None


@dataclass
class Choice:
    stage: str
    role: str
    tier: str
    reason: str
    candidates: list[Entry]
    notices: list[str] = field(default_factory=list)
    strictness: str | None = None

    @property
    def first(self) -> Entry | None:
        return self.candidates[0] if self.candidates else None


def _tier_move(tier: str, around: int) -> str:
    index = max(0, min(len(TIERS) - 1, TIERS.index(tier) + around))
    return TIERS[index]


def tier_choose(
    base_value: str,
    stage: str,
    size: str | None,
    risk: str | None,
    failures: int,
    rules: dict[str, Any],
) -> tuple[str, list[str]]:
    tier = base_value
    reasons = [f"base value {base_value}"]
    raise_ = rules.get("raise_if") or {}
    lower = rules.get("lower_if") or {}
    features = {"size": size, "risk": risk}
    hits_raise = [k for k, v in raise_.items() if features.get(k) == v]
    if hits_raise:
        new = _tier_move(tier, 1)
        reasons.append(", ".join(f"{_name(k)} {features[k]}" for k in hits_raise))
        if new == tier:
            reasons.append("already the highest tier")
        tier = new
    elif lower and all(features.get(k) == v for k, v in lower.items()):
        if stage in (rules.get("lower_allowed") or []) and stage != "acceptance":
            tier = _tier_move(tier, -1)
            reasons.append(", ".join(f"{_name(k)} {v}" for k, v in lower.items()))
        else:
            reasons.append(f"lowering not allowed at stage {stage}")
    if failures >= int(rules.get("escalation_after_rounds", 2)):
        new = _tier_move(tier, 1)
        reasons.append(f"escalation after {failures} unsuccessful rounds")
        if new == tier:
            reasons.append("already the highest tier")
        tier = new
    return tier, reasons


def _name(feature: str) -> str:
    return {"size": "size", "risk": "risk"}.get(feature, feature)


def choose(
    catalog: Catalog,
    settings: dict[str, Any],
    project: str,
    stage: str,
    role: str,
    size: str | None = None,
    risk: str | None = None,
    failures: int = 0,
    forbidden_models: set[str] | None = None,
    overwrite: dict[str, str] | None = None,
    available: Callable[[str], bool] | None = None,
    only_tier: str | None = None,
    foreign_to: str | None = None,
) -> Choice:
    """Chooses tier and candidates for a step. Pure, without side effects.

    ``only_tier`` admits only entries the catalog itself lists in this tier, neither raised nor lowered nor
    replaced by a fixed model (DI-84). ``foreign_to`` admits only entries of a known other provider."""
    phase = dict((settings.get("phases") or {}).get(stage) or {})
    role_cfg = dict((phase.get("roles") or {}).get(role) or {})
    phase.pop("roles", None)
    default = {**phase, **role_cfg}
    if overwrite and role in overwrite:
        default["model"] = overwrite[role]

    base_value = default.get("tier") or catalog.base_value(stage, role)
    tier, reasons = tier_choose(
        base_value, stage, size, risk, failures, settings.get("tier_choice") or {}
    )
    if only_tier:
        tier, reasons = only_tier, ["the only tier admitted at this stage"]
    notices: list[str] = []
    private = bool(settings.get("private"))
    forbidden = forbidden_models or set()

    def candidates_for(tier_x: str) -> list[Entry]:
        listing = [copy.deepcopy(e) if only_tier else e for e in catalog.entries if e.tier == tier_x]
        if only_tier:
            listing = [e for e in listing if default.get("executor") in (None, "", e.executor)
                       and default.get("model") in (None, "", e.model)]
        elif default.get("executor"):
            listing = [e for e in listing if e.executor == default["executor"]]
            if not listing:
                template = next((e for e in catalog.entries if e.executor == default["executor"]), None)
                if template is None:
                    return []
                listing = [copy.deepcopy(template)]
                listing[0].tier = tier_x
        if default.get("model") and not only_tier:
            adjusted = []
            for entry in listing or [e for e in catalog.entries if e.tier == tier_x][:1]:
                entry = copy.deepcopy(entry)
                entry.model = default["model"]
                entry.name = f"{entry.executor}:{entry.model}"
                adjusted.append(entry)
            listing = adjusted
        if default.get("think") is not None:
            for entry in listing:
                entry.think = bool(default["think"])
        allowed = [e for e in listing if e.allowed_for(project, private)]
        if len(allowed) < len(listing):
            notices.append(f"{len(listing) - len(allowed)} entry/entries not approved for {project}")
        allowed = [e for e in allowed if not (e.model and e.model in forbidden)]
        if foreign_to is not None:
            allowed = [e for e in allowed if e.provider and e.provider != foreign_to]
        if available is not None:
            allowed.sort(key=lambda e: not available(e.executor))
        return allowed

    candidates = candidates_for(tier)
    if not candidates and tier != base_value and not only_tier:
        # A raise breaks a limit: it stays at the allowed value.
        index = TIERS.index(tier)
        while index > 0 and not candidates:
            index -= 1
            candidates = candidates_for(TIERS[index])
            if candidates:
                notices.append(f"tier {tier} not allowed, stays at {TIERS[index]}")
                tier = TIERS[index]
    if not candidates:
        notices.append("no allowed catalog entry")
    return Choice(
        stage=stage,
        role=role,
        tier=tier,
        reason=f"{tier}: " + ", ".join(reasons),
        candidates=candidates,
        notices=notices,
        strictness=default.get("strictness"),
    )
