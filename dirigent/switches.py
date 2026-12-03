"""Switches per project: phases, roles and capabilities on and off (DI-49).

Everything is in ``.claude/workflow.json`` (the ``"dirigent"`` section takes precedence).
The file in the project folder is read; executors work in their own
work folders and the file is locked for them (DI-13). An executor therefore
cannot switch a role off for itself.

- ``"phases": {"research": false}`` switches a stage off. Plugins can use the same
  notation; phase names the playbook does not know belong to the plugin and
  are skipped.
- ``"roles": {"quality": false, "accessibility": true}`` takes a role out
  of all stages or switches an optional role (``"optional": true``
  in the playbook) on. Unknown role names are an error.
- ``"capabilities": {"net": false}`` takes the tools away from a capability.

Required are stages of type ``gate`` and ``human``, acceptance, stages
with ``rework`` and those with ``"required": true``. They cannot be
switched off; trying is an error, so that nobody expects an effect
the code does not have. A verdict or execution stage that has lost all
roles is dropped; if it is required, that is an error too.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .common import DirigentError

if TYPE_CHECKING:
    from .playbook import Playbook, Stage

CAPABILITIES = ("net",)
WITH_ROLES = ("execution", "verdict", "swarm")


def required(stage: "Stage") -> bool:
    return (
        stage.type_ in ("gate", "human")
        or (stage.gate or stage.name) == "acceptance"
        or bool(stage.raw.get("rework"))
        or bool(stage.raw.get("required"))
    )


@dataclass
class Switches:
    phases_off: set[str] = field(default_factory=set)
    roles_off: set[str] = field(default_factory=set)
    roles_on: set[str] = field(default_factory=set)
    capabilities_off: set[str] = field(default_factory=set)

    @classmethod
    def read(cls, settings: dict[str, Any], flow: "Playbook") -> "Switches":
        switches = cls()
        names = {s.name for s in flow.stages}
        for name, value in (settings.get("phases") or {}).items():
            if value is False and name in names:
                switches.phases_off.add(name)
        roles = settings.get("roles") or {}
        if not isinstance(roles, dict):
            raise DirigentError("roles must be an object: {\"role\": true | false}")
        for name, value in roles.items():
            if str(name).startswith("_"):
                continue
            if name not in flow.roles:
                near = difflib.get_close_matches(name, sorted(flow.roles), n=1)
                raise DirigentError(f"roles: {name!r} does not exist in playbook {flow.name}"
                                     + (f" (did you mean {near[0]!r}?)" if near else ""))
            if not isinstance(value, bool):
                raise DirigentError(f"roles.{name} must be true or false")
            (switches.roles_on if value else switches.roles_off).add(name)
        for name, value in (settings.get("capabilities") or {}).items():
            if str(name).startswith("_") or not isinstance(value, bool):
                continue  # Plugins use the key per phase with lists
            if name not in CAPABILITIES:
                raise DirigentError(f"capabilities: {name!r} unknown, known: {', '.join(CAPABILITIES)}")
            if not value:
                switches.capabilities_off.add(name)
        switches.verify(flow)
        return switches

    def role_active(self, flow: "Playbook", role: str) -> bool:
        if role in self.roles_off:
            return False
        if (flow.roles.get(role) or {}).get("optional"):
            return role in self.roles_on
        return True

    def roles(self, flow: "Playbook", stage: "Stage") -> list[str]:
        return [r for r in stage.roles if self.role_active(flow, r)]

    def stage_active(self, flow: "Playbook", stage: "Stage") -> bool:
        if stage.name in self.phases_off:
            return False
        if stage.type_ in WITH_ROLES and stage.roles and not self.roles(flow, stage):
            return False
        return True

    def capability(self, name: str) -> bool:
        return name not in self.capabilities_off

    def verify(self, flow: "Playbook") -> None:
        for stage in flow.stages:
            if required(stage) and not self.stage_active(flow, stage):
                reason = "disabled" if stage.name in self.phases_off else "without roles"
                raise DirigentError(f"stage {stage.name} is required and cannot be switched off ({reason})")
        off = {s.name for s in flow.stages if not self.stage_active(flow, s)}
        for stage in flow.stages:
            for field in ("other_model_as", "other_family_as"):
                other = stage.raw.get(field)
                if other in off and stage.name not in off:
                    raise DirigentError(f"stage {stage.name} needs {other} ({field}), which is switched off")

    def overview(self, flow: "Playbook") -> list[dict[str, Any]]:
        """Per stage: does it run, with which roles, and why not."""
        lines = []
        for stage in flow.stages:
            active = self.stage_active(flow, stage)
            if stage.name in self.phases_off:
                reason = "switched off (phases)"
            elif not active:
                reason = "all roles switched off"
            elif required(stage):
                reason = "required"
            elif stage.raw.get("planning_from"):
                reason = f"from planning level {stage.raw['planning_from']}"
            else:
                reason = ""
            lines.append({
                "stage": stage.name,
                "type": stage.type_,
                "active": active,
                "reason": reason,
                "roles": self.roles(flow, stage),
                "roles_off": [r for r in stage.roles if not self.role_active(flow, r)],
            })
        return lines
