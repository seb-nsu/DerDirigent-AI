"""Playbook: a folder of data that the core reads without understanding it.

Structure (concept, section “Structure of a playbook”)::

    package.json           name, version, stages, roles, check configuration
    roles/*.md             role text per role; roles/<role>/*.md is appended
    working_method/*.md    extra rules per role, independent of the executor
    gates/*.json           one file per gate with fixed fields
    strictness.json        what light, standard and full mean
    intake.json            rules of the intake gate
    checks/*.json          per stage: what must happen and what must not
    tasks/*.json           fixed tasks for comparison runs (DI-12)
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import legacy
from .catalog import TIERS
from .common import DirigentError, hash_text, json_read, fits

STANDARD_FOLDER = Path(__file__).parent / "playbooks"
STAGE_TYPES = {"execution", "gate", "verdict", "external_effect", "human", "tool", "script", "swarm"}
GATE_FIELDS = {"trigger", "kind", "provided", "check", "verdicts", "way_back"}

# Known fields. An unknown field is an error, so that a typo
# (“parralel”) does not stay silently without effect (idea from openrig, workflow-validator).
PACKAGE_FIELDS = {"name", "version", "description", "source", "max_rounds", "stages", "roles", "check_config"}
STAGE_FIELDS = {
    "name", "type", "kind", "roles", "write_area", "gate", "hold", "action", "command", "rework",
    "specialist_roles", "parallel", "other_model_as", "other_family_as", "text", "needs", "cost", "environment",
    # planning control, user path, swarm
    "planning_from", "user_path", "blind", "count", "personas", "question", "fields", "threshold", "way_back", "seed", "result",
    # recheck only on the correction (DI-45)
    "recheck",
    # cannot be switched off by the switches of the project (DI-49)
    "required",
    # the stage writes the plan of the package; the code checks its form (DI-80)
    "plan",
    # the checker does not see notes and verdicts of the others (DI-83)
    "independent",
    # only models of this tier are admitted, no fallback to another one (DI-84)
    "only_tier",
}
# dropped_if_only: patterns; if a package changes only matching paths, the role does not check (DI-47)
# optional: the role runs only when the project switches it on with "roles": {"<role>": true} (DI-49)
# source: origin of an imported role text (DI-53)
ROLES_FIELDS = {"text", "working_method", "capabilities", "dropped_if_only", "optional", "source"}
GATE_ALL_FIELDS = GATE_FIELDS | {"decision", "seed_value"}
# Fields that are declared but not enforced by the core. They are allowed,
# but the preflight check names them, so that nobody expects an effect.
DESCRIPTIVE = {
    "stage": {"kind"},
    "role": {"capabilities"},  # only net has an effect (DI-54), the others describe
    "gate": {"trigger", "provided"},
    "package": {"description", "source"},
}
PLANNING_LEVELS = ("P0", "P1", "P2", "P3", "P4")


def _unknown(where: str, fields: set[str], known: set[str]) -> None:
    foreign = sorted(set(fields) - known)
    if not foreign:
        return
    parts = []
    for field in foreign:
        near = difflib.get_close_matches(field, sorted(known), n=1)
        parts.append(f"{field!r}" + (f" (meant: {near[0]!r}?)" if near else ""))
    raise DirigentError(f"{where}: unknown fields {', '.join(parts)}")


@dataclass
class Stage:
    name: str
    type_: str
    kind: str = "automatic"
    roles: list[str] = field(default_factory=list)
    write_area: list[str] = field(default_factory=list)
    gate: str | None = None
    hold: str | None = None
    action: str | None = None
    command: list[str] | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def writing(self) -> bool:
        return bool(self.write_area)


@dataclass
class Playbook:
    folder: Path
    name: str
    version: str
    stages: list[Stage]
    roles: dict[str, dict[str, Any]]
    gates: dict[str, dict[str, Any]]
    strictness: dict[str, dict[str, Any]]
    intake: dict[str, Any]
    check_config: list[str]
    max_rounds: int
    raw: dict[str, Any]
    descriptive: dict[str, int] = field(default_factory=dict)
    switches: Any = None  # switches of the project (DI-49), set by the machine

    def notice_descriptive(self) -> str:
        """Fields that are read but not enforced (for the preflight check)."""
        if not self.descriptive:
            return ""
        text = "descriptive, not enforced: " + ", ".join(f"{k} ({v}×)" for k, v in sorted(self.descriptive.items()))
        if "role.capabilities" in self.descriptive:
            text += "; of the capabilities only net has an effect (web tools, DI-54)"
        return text

    @property
    def work_stages(self) -> set[str]:
        """Stages whose changes are the work (``rework``); the evidence gate measures them."""
        names = {s.name for s in self.stages if s.raw.get("rework")}
        return names or {s.name for s in self.stages if s.writing}

    @classmethod
    def load(cls, name_or_path: str | Path, base: Path | None = None) -> "Playbook":
        candidate = Path(name_or_path)
        if not candidate.is_absolute() and base is not None and (base / candidate).is_dir():
            folder = base / candidate
        elif candidate.is_dir():
            folder = candidate
        else:
            # Bundled playbooks had German names before version 1.0 (spiel, doku, geschaeftsidee).
            folder = STANDARD_FOLDER / legacy.name(str(name_or_path))
        data = json_read(folder / "package.json")
        if data is None and (folder / "paket.json").is_file():
            raise DirigentError(f"playbook {folder} has the old format (paket.json); convert with: dirigent migrate --playbook {folder}")
        if not isinstance(data, dict):
            raise DirigentError(f"playbook {name_or_path!r} not found ({folder})")
        _unknown(f"playbook {folder.name}", set(data), PACKAGE_FIELDS)
        descriptive: dict[str, int] = {}
        for field in set(data) & DESCRIPTIVE["package"]:
            descriptive[f"package.{field}"] = 1
        for role, spec in (data.get("roles") or {}).items():
            if not isinstance(spec, dict):
                raise DirigentError(f"role {role}: values must be an object")
            _unknown(f"role {role}", set(spec), ROLES_FIELDS)
            for field in set(spec) & DESCRIPTIVE["role"]:
                descriptive[f"role.{field}"] = descriptive.get(f"role.{field}", 0) + 1
        stages = []
        for raw in data.get("stages", []):
            _unknown(f"stage {raw.get('name')}", set(raw), STAGE_FIELDS)
            for field in set(raw) & DESCRIPTIVE["stage"]:
                descriptive[f"stage.{field}"] = descriptive.get(f"stage.{field}", 0) + 1
            if raw.get("recheck") not in (None, "full", "delta"):
                raise DirigentError(f"stage {raw.get('name')}: recheck must be full or delta")
            if raw.get("planning_from") is not None and raw.get("planning_from") not in PLANNING_LEVELS:
                raise DirigentError(f"stage {raw.get('name')}: planning_from must be one of {', '.join(PLANNING_LEVELS)}")
            if raw.get("plan") and raw.get("type") != "execution":
                raise DirigentError(f"stage {raw.get('name')}: plan needs the type execution")
            if raw.get("only_tier") not in (None, *TIERS):
                raise DirigentError(f"stage {raw.get('name')}: only_tier must be one of {', '.join(TIERS)}")
            if raw.get("independent") and raw.get("type") != "verdict":
                raise DirigentError(f"stage {raw.get('name')}: independent needs the type verdict")
            if raw.get("type") not in STAGE_TYPES:
                raise DirigentError(f"stage {raw.get('name')}: unknown type {raw.get('type')!r}")
            stages.append(
                Stage(
                    name=raw["name"],
                    type_=raw["type"],
                    kind=raw.get("kind", "automatic"),
                    roles=list(raw.get("roles", [])),
                    write_area=list(raw.get("write_area", [])),
                    gate=raw.get("gate"),
                    hold=raw.get("hold"),
                    action=raw.get("action"),
                    command=raw.get("command"),
                    raw=raw,
                )
            )
        names = [s.name for s in stages]
        if len(set(names)) != len(names):
            raise DirigentError("stage names in the playbook are not unique")
        gates = {}
        for file in sorted((folder / "gates").glob("*.json")):
            gate = json_read(file)
            _unknown(f"gate {file.name}", set(gate), GATE_ALL_FIELDS)
            for field in set(gate) & DESCRIPTIVE["gate"]:
                descriptive[f"gate.{field}"] = descriptive.get(f"gate.{field}", 0) + 1
            absent = GATE_FIELDS - set(gate)
            if absent:
                raise DirigentError(f"gate {file.name}: fields missing: {', '.join(sorted(absent))}")
            if gate["kind"] not in ("code", "verdict"):
                raise DirigentError(f"gate {file.name}: kind must be code or verdict")
            for verdict, target in gate["way_back"].items():
                if verdict not in gate["verdicts"]:
                    raise DirigentError(f"gate {file.name}: way back for unknown verdict {verdict!r}")
                if target not in names and target not in ("next", "backlog", "halt"):
                    raise DirigentError(f"gate {file.name}: way back to unknown stage {target!r}")
            gates[file.stem] = gate
        roles_specs = dict(data.get("roles", {}))
        for stage in stages:
            if stage.gate and stage.gate not in gates:
                raise DirigentError(f"stage {stage.name}: gate {stage.gate!r} missing")
            if stage.type_ == "swarm":
                for field in ("personas", "question", "fields"):
                    if not stage.raw.get(field):
                        raise DirigentError(f"stage {stage.name}: swarm needs {field}")
                if not stage.roles:
                    raise DirigentError(f"stage {stage.name}: swarm needs a role")
            if stage.type_ in ("gate", "verdict") and not (stage.gate or stage.name) in gates:
                raise DirigentError(f"stage {stage.name}: gate {(stage.gate or stage.name)!r} missing")
            for role in stage.roles:
                text_path = folder / (roles_specs.get(role) or {}).get("text", f"roles/{role}.md")
                if not text_path.is_file():
                    raise DirigentError(f"stage {stage.name}: role text for {role} missing ({text_path.name})")
            target = stage.raw.get("way_back")
            if target and target not in names and target not in ("backlog", "halt"):
                raise DirigentError(f"stage {stage.name}: way back to unknown stage {target!r}")
            for field in ("other_model_as", "other_family_as"):
                other = stage.raw.get(field)
                if other and other not in names:
                    raise DirigentError(f"stage {stage.name}: {field} names unknown stage {other!r}")
        return cls(
            folder=folder,
            name=data.get("name", folder.name),
            version=str(data.get("version", "1")),
            stages=stages,
            roles=dict(data.get("roles", {})),
            gates=gates,
            strictness=json_read(folder / "strictness.json", {}) or {},
            intake=json_read(folder / "intake.json", {}) or {},
            check_config=list(data.get("check_config", [])),
            max_rounds=int(data.get("max_rounds", 3)),
            raw=data,
            descriptive=descriptive,
        )

    # Access --------------------------------------------------------------------

    def stage(self, name: str) -> Stage:
        for stage in self.stages:
            if stage.name == name:
                return stage
        raise DirigentError(f"stage {name!r} does not exist in playbook {self.name}")

    def next_(self, name: str) -> Stage | None:
        names = [s.name for s in self.stages]
        index = names.index(name)
        return self.stages[index + 1] if index + 1 < len(self.stages) else None

    @property
    def stage_types(self) -> dict[str, str]:
        return {s.name: s.type_ for s in self.stages}

    def role_text(self, role: str) -> str:
        spec = self.roles.get(role, {})
        path = self.folder / spec.get("text", f"roles/{role}.md")
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError as error:
            raise DirigentError(f"role text for {role} missing: {path}") from error
        # Companion files (such as the checklist by attack classes) belong to the
        # role text. They are appended, because an isolated executor
        # sees only the worktree, not the folder of the playbook.
        for companion in sorted((path.parent / path.stem).glob("*.md")):
            text = text.rstrip() + "\n\n" + companion.read_text(encoding="utf-8")
        return text

    def working_method(self, role: str) -> str:
        spec = self.roles.get(role, {})
        if not spec.get("working_method"):
            return ""
        return (self.folder / spec["working_method"]).read_text(encoding="utf-8")

    def role_dropped(self, role: str, paths: list[str]) -> bool:
        """True when the package changes only paths where the role has nothing to check (DI-47)."""
        pattern = self.roles.get(role, {}).get("dropped_if_only")
        return bool(pattern) and bool(paths) and all(fits(p, pattern) for p in paths)

    def roles_for(self, stage: Stage, strictness: str) -> list[str]:
        """Which roles a stage fills at this strictness."""
        rule = self.strictness.get(strictness, {})
        roles = self.switches.roles(self, stage) if self.switches is not None else list(stage.roles)
        # Optional roles switched on (DI-49) do not count against max_specialist_roles: whoever
        # switches them on explicitly should not silently lose them through the strictness.
        optional = [r for r in roles if (self.roles.get(r) or {}).get("optional")]
        roles = [r for r in roles if r not in optional]
        at_most = rule.get("max_specialist_roles")
        if stage.type_ == "verdict" and stage.raw.get("specialist_roles") and at_most is not None:
            roles = roles[: int(at_most)]
        return roles + optional

    def cross_check(self, strictness: str) -> list[str]:
        return list(self.strictness.get(strictness, {}).get("cross_check", ["critical", "important"]))

    def fingerprint(self) -> str:
        """Hash over all files of the package (for comparison runs, DI-21)."""
        parts = []
        for file in sorted(p for p in self.folder.rglob("*") if p.is_file()):
            parts.append(str(file.relative_to(self.folder)).replace("\\", "/"))
            parts.append(hash_text(file.read_bytes()))
        return hash_text("\n".join(parts))
