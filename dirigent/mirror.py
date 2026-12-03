"""GitHub Projects as a mirror of the state (DI-03).

Packages become issues, slices become sub-issues, the state a field. The
files in the repository stay the only source: changes in the GitHub project
are not read back. Every sub-issue gets the same iteration as its
package, because GitHub does not inherit it. Without access the Dirigent carries on
unchanged and reports the mirror as not executed.

Exactly one thing is read back, and only when ``mirror.read_back`` is switched on in
the project file of the main branch: the single-select field
``Approval`` with the value ``approved``. It acts like ``dirigent approve``,
but only when all conditions hold:

- the package waits, and the reason is in ``mirror.reasons``
  (default: only ``acceptance_confirm``);
- the click is newer than the hold;
- whoever clicked is in ``mirror.approvers``;
- whoever clicked is not the GitHub account with which ``gh`` is signed in on this
  machine (``mirror.foreign_account``, default on). Executors
  run with the same home folder and could click with this account themselves.

Afterwards the Dirigent clears the field, so a click counts only once. Everything
else in the project (columns, titles, state) is never read back. The old
field names ``Zustand`` and ``Freigabe`` still work.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

from . import legacy
from .common import DirigentError, json_read, json_write, time_read
from .state import display

if TYPE_CHECKING:
    from .machine import Machine

Runner = Callable[[list[str]], tuple[int, str, str]]

FIELDS_QUERY = """
query($owner: String!, $number: Int!) {
  user(login: $owner) { projectV2(number: $number) { ...P } }
  organization(login: $owner) { projectV2(number: $number) { ...P } }
}
fragment P on ProjectV2 {
  id
  fields(first: 50) { nodes {
    ... on ProjectV2Field { id name dataType }
    ... on ProjectV2SingleSelectField { id name dataType options { id name } }
    ... on ProjectV2IterationField { id name dataType configuration { iterations { id title } } }
  } }
}
"""

VALUE_QUERY = """
query($item: ID!, $field: String!) {
  node(id: $item) { ... on ProjectV2Item {
    fieldValueByName(name: $field) {
      ... on ProjectV2ItemFieldSingleSelectValue { name updatedAt creator { login } }
    }
  } }
}
"""


def gh_runner(arguments: list[str]) -> tuple[int, str, str]:
    if not shutil.which("gh"):
        return 127, "", "gh not found"
    run = subprocess.run(["gh", *arguments], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return run.returncode, run.stdout, run.stderr


@dataclass
class Mirror:
    machine: "Machine"
    owner: str
    number: int
    repo: str
    runner: Runner = gh_runner
    messages: list[str] = field(default_factory=list)

    @property
    def mapping_path(self):
        return self.machine.project.home_dir / "mirror.json"

    def _gh(self, *arguments: str) -> str:
        code, off, error = self.runner(list(arguments))
        if code != 0:
            raise RuntimeError(error.strip() or f"gh {' '.join(arguments[:3])} failed")
        return off

    def plan(self) -> list[dict[str, Any]]:
        """What the mirror would do, without doing anything."""
        state = self.machine.state()
        types = self.machine.flow.stage_types
        mapping = json_read(self.mapping_path, {}) or {}
        steps = []
        for package in self.machine.packages():
            ps = state["packages"].get(package.id)
            value = display(ps, types) if ps else (package.status or "open")
            present = mapping.get(package.id, {})
            steps.append({"package": package.id, "title": f"[{package.id}] {package.story}", "state": value,
                             "issue": present.get("issue"), "slices": package.slices,
                             "iteration": package.raw.get("iteration") or None, "text": package.criteria_text})
        return steps

    def execute(self) -> dict[str, Any]:
        project = self.machine.project
        try:
            fields = self._fields()
        except Exception as error:  # noqa: BLE001 - without access the Dirigent carries on
            project.event("mirror", result="not_executed", reason=str(error)[:300])
            return {"result": "not_executed", "reason": str(error)}
        mapping = json_read(self.mapping_path, {}) or {}
        error_listing = []
        for step in self.plan():
            try:
                entry = mapping.setdefault(step["package"], {"slices": {}})
                if not entry.get("issue"):
                    url = self._gh("issue", "create", "--repo", self.repo, "--title", step["title"],
                                   "--body", step["text"] + "\n\nMirrored by the Dirigent; the source is the repository.").strip()
                    entry["issue"] = int(url.rstrip("/").split("/")[-1])
                    entry["url"] = url
                if not entry.get("item"):
                    entry["item"] = self._item(entry["url"])
                self._field_set(fields, entry["item"], "State", step["state"])
                if step["iteration"]:
                    self._field_set(fields, entry["item"], "Iteration", step["iteration"])
                for slice_ in step["slices"]:
                    sub = entry["slices"].setdefault(slice_, {})
                    if not sub.get("issue"):
                        url = self._gh("issue", "create", "--repo", self.repo, "--title", f"[{step['package']}] {slice_}",
                                       "--body", f"Slice of {step['package']}.").strip()
                        sub["issue"] = int(url.rstrip("/").split("/")[-1])
                        sub["url"] = url
                        key_id = json.loads(self._gh("api", f"repos/{self.repo}/issues/{sub['issue']}"))["id"]
                        self._gh("api", "-X", "POST", f"repos/{self.repo}/issues/{entry['issue']}/sub_issues",
                                 "-F", f"sub_issue_id={key_id}")
                    if not sub.get("item"):
                        sub["item"] = self._item(sub["url"])
                    self._field_set(fields, sub["item"], "State", step["state"])
                    if step["iteration"]:  # GitHub does not inherit the iteration
                        self._field_set(fields, sub["item"], "Iteration", step["iteration"])
            except Exception as error:  # noqa: BLE001
                error_listing.append(f"{step['package']}: {error}")
        json_write(self.mapping_path, mapping)
        result = "executed" if not error_listing else "partial"
        project.event("mirror", result=result, error=len(error_listing))
        return {"result": result, "error": error_listing}

    def read_back(self) -> dict[str, Any]:
        """Reads approvals by click back (see the module description)."""
        machine = self.machine
        settings = machine.project.settings_main_branch().get("mirror") or {}
        if not settings.get("read_back"):
            return {"result": "off", "approved": [], "refused": []}
        approvers = {str(n).lower() for n in settings.get("approvers") or []}
        if not approvers:
            raise DirigentError("mirror.approvers is empty: without a list no approval is read back")
        reasons = set(settings.get("reasons") or ["acceptance_confirm"])
        own = None
        if settings.get("foreign_account", True):
            try:
                own = str(json.loads(self._gh("api", "user")).get("login") or "").lower() or None
            except Exception as error:  # noqa: BLE001
                return self._not_read(f"signed-in gh account cannot be determined: {error}")
            if not own:
                return self._not_read("signed-in gh account cannot be determined")
        try:
            fields = self._fields()
        except Exception as error:  # noqa: BLE001
            return self._not_read(str(error))
        field = _field(fields, "Approval")
        if not field or field.get("options") is None:
            return self._not_read("single-select field Approval missing in the GitHub project")
        mapping = json_read(self.mapping_path, {}) or {}
        approved, refused = [], []
        for package_id, entry in sorted(mapping.items()):
            if not entry.get("item"):
                continue
            value = self._approval_value(entry["item"], field["name"])
            if not value or str(value.get("name", "")).lower() not in ("approved", "freigegeben"):
                continue
            login = str(((value.get("creator") or {}).get("login")) or "").lower()
            ps = machine.state()["packages"].get(package_id) or {}
            waits = ps.get("waits")
            reason = None
            if not waits:
                reason = "package does not wait"
            elif waits["reason"] not in reasons:
                reason = f"hold {waits['reason']} cannot be approved by click"
            elif not value.get("updatedAt") or time_read(value["updatedAt"]) <= time_read(waits["since"]):
                reason = "click is older than the hold"
            elif login not in approvers:
                reason = f"{login or 'unknown'} is not in mirror.approvers"
            elif own and login == own:
                reason = f"{login} is the gh account of this machine; executors could click with it themselves"
            if reason is None:
                try:
                    machine.approve(package_id, origin={"source": "github_project", "login": login,
                                                           "time": value["updatedAt"]})
                    approved.append(package_id)
                except DirigentError as error:
                    reason = str(error)
            if reason is not None:
                refused.append({"package": package_id, "reason": reason})
                machine.e("notice", package=package_id, text=f"approval from the GitHub project rejected: {reason}")
            try:
                self._gh("project", "item-edit", "--id", entry["item"], "--project-id", fields["id"],
                         "--field-id", field["id"], "--clear")
            except Exception as error:  # noqa: BLE001
                self.messages.append(f"{package_id}: field Approval not cleared ({error})")
        return {"result": "read", "approved": approved, "refused": refused}

    def _not_read(self, reason: str) -> dict[str, Any]:
        self.machine.project.event("mirror", result="not_read_back", reason=reason[:300])
        return {"result": "not_read", "reason": reason, "approved": [], "refused": []}

    def _approval_value(self, item: str, name: str = "Approval") -> dict[str, Any] | None:
        off = self._gh("api", "graphql", "-f", f"query={VALUE_QUERY}", "-f", f"item={item}", "-f", f"field={name}")
        nodes = (json.loads(off).get("data") or {}).get("node") or {}
        return nodes.get("fieldValueByName")

    def _fields(self) -> dict[str, Any]:
        off = self._gh("api", "graphql", "-f", f"query={FIELDS_QUERY}", "-f", f"owner={self.owner}",
                       "-F", f"number={self.number}")
        data = json.loads(off).get("data") or {}
        project = (data.get("user") or {}).get("projectV2") or (data.get("organization") or {}).get("projectV2")
        if not project:
            raise RuntimeError(f"GitHub project {self.owner}/{self.number} not found")
        return {"id": project["id"], "fields": {f["name"]: f for f in project["fields"]["nodes"] if f}}

    def _item(self, url: str) -> str:
        off = self._gh("project", "item-add", str(self.number), "--owner", self.owner, "--url", url, "--format", "json")
        return json.loads(off)["id"]

    def _field_set(self, fields: dict[str, Any], item: str, name: str, value: str) -> None:
        field = _field(fields, name)
        if not field:
            self.messages.append(f"field {name} missing in the GitHub project")
            return
        arguments = ["project", "item-edit", "--id", item, "--project-id", fields["id"], "--field-id", field["id"]]
        if field.get("options") is not None:
            names = {value.lower(), *(old.lower() for old, new in legacy.table().items() if new == value)}
            option = next((o for o in field["options"] if o["name"].lower() in names), None)
            if option is None:
                self.messages.append(f"option {value!r} missing in field {name}")
                return
            arguments += ["--single-select-option-id", option["id"]]
        elif field.get("configuration") is not None:
            iteration = next((i for i in field["configuration"]["iterations"] if i["title"] == value), None)
            if iteration is None:
                self.messages.append(f"iteration {value!r} missing")
                return
            arguments += ["--iteration-id", iteration["id"]]
        else:
            arguments += ["--text", value]
        self._gh(*arguments)


def mirror_build(machine: "Machine", owner: str | None = None, number: int | None = None,
                  repo: str | None = None, runner: Runner = gh_runner) -> Mirror:
    """Mirror with values from the command line or from ``mirror`` in the project file."""
    settings = machine.project.settings_main_branch().get("mirror") or {}
    owner = owner or settings.get("owner")
    number = number or settings.get("number")
    repo = repo or settings.get("repo")
    if not (owner and number and repo):
        raise DirigentError("mirror needs owner, number and repo (command line or mirror in .claude/workflow.json)")
    return Mirror(machine, owner, int(number), repo, runner)


# Field names before version 1.0; a project set up back then keeps working.
OLD_FIELDS = {"State": "Zustand", "Approval": "Freigabe"}


def _field(fields: dict[str, Any], name: str) -> dict[str, Any] | None:
    found = fields["fields"].get(name) or fields["fields"].get(OLD_FIELDS.get(name, ""))
    return found
