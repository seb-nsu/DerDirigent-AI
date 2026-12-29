"""External effect and holds: pull request, human, approval, partial result, observing.

Part of the class ``Machine`` (see ``machine.py``), as a file of its own, so that
a session reads only the part it works on."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import json
import re
import secrets
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import backlog as backlog_module
from . import findings as findings_module
from . import variants as variants_module
from . import legacy, isolation, notification, ci, gitops, envelope, net_guard, usage_limit, redact, swarm, guard
from .playbook import Playbook, Stage
from .executor import Directory
from .executor.contract import Assignment, Result, ProcessBook, process_execute, environment_build
from .backlog import Package
from .budget import Budget
from .common import DirigentError, home, now, fits, lock, time_read, time_text
from .catalog import Entry, Catalog, Choice, choose
from .project import Project, check_command_read
from .journal import JournalError
from .frame import Frame, address_find
from .stop import imprint_verify, stop_active
from .gates import NOTES_DIR, evidence_valid, evidence_gate, diff_verify
from .state import STATES, fold
from .machine_base import (
    Outcome,
    ERROR_SERIES,
    Halt,
    RunResult,
    Options,
    CLOSING_WORDS,
    INCOMPLETE,
    _key_id,
    shortcuts,
    json_block,
    models_equal,
    note_path_rel,
)


class HoldMixin:
    """Mixin for ``Machine``; expects its attributes."""

    def _external_effect(self, run: str, package: Package, stage: Stage, folder: Path) -> str | RunResult:
        ps = self.package_state(package.id)
        if stage.action != "pull_request":
            return self.halt(package.id, "external_effect", f"action {stage.action} is not connected")
        if ps["pull_request"] or not (self.settings.get("pull_request") or {}).get("open", True):
            return "next"
        head = gitops.commit_of(folder)
        if not evidence_valid(ps["last_evidence"], head):
            return "evidence"
        step = f"{run}:{package.id}:{stage.name}"
        self._stop_verify(package)
        self.e("step_started", step=step, run=run, package=package.id, stage=stage.name, role="dirigent",
               executor="dirigent", external_effect=True)
        status, url, reason = self._pull_request_open(package, folder)
        self.e("step_finished", step=step, run=run, package=package.id, stage=stage.name, status=status,
               reason=reason, cost={"amount": 0.0, "unit": self.budget().unit}, free_of_cost=True)
        if status == "ok":
            self.e("pull_request", package=package.id, url=url, draft=True)
        else:
            self.e("notice", package=package.id, text=f"pull request not opened ({reason}); submit branch {self.branch(package.id)} by hand")
        return "next"

    def _not_run(self, package_id: str) -> list[str]:
        """Checks that did not run although they are switched on (DI-84), since the last pass."""
        warnings: dict[str, str] = {}
        for e in self.events():
            if e.get("package") != package_id:
                continue
            if e["kind"] == "role_skipped" and e.get("warning"):
                warnings[f"{e['stage']}/{e['role']}"] = str(e.get("reason"))
            elif e["kind"] == "stage_reached" or (e["kind"] == "approval" and e.get("restart")):
                for key in [k for k in warnings if k.startswith(f"{e.get('stage')}/") or e["kind"] == "approval"]:
                    del warnings[key]
        return [f"{key} did not run: {reason}" for key, reason in warnings.items()]

    def pr_text(self, package: Package) -> str:
        ps = self.package_state(package.id)
        evidence = ps["last_evidence"] or {}
        text = (
            f"Package {package.id}: {package.story}\n\n"
            + (f"Reference: issue {package.raw['issue']}\n\n" if package.raw.get("issue") else "")
            + f"Acceptance criteria:\n{package.criteria_text}\n\n"
            f"Evidence gate: {evidence.get('result', 'not_checked')} for commit {evidence.get('commit', 'missing')}.\n"
            f"Rounds: {ps['rounds_total']}. State: {ps['state'] or 'open'}.\n\n"
            + "".join(f"Warning: {w}.\n\n" for w in self._not_run(package.id))
            + (f"Variants of the implementation, chosen V{ps['variants']['chosen']}:\n"
               + "\n".join(variants_module.text(ps["variants"]["variants"])) + "\n\n" if ps.get("variants") else "")
            + "This pull request stays a draft until you confirm the acceptance (dirigent approve). "
            "The merge closes nothing automatically."
        )
        return CLOSING_WORDS.sub(lambda m: m.group(0).replace("#", "No. "), text)

    def _pull_request_open(self, package: Package, folder: Path) -> tuple[str, str | None, str]:
        if not shutil.which("gh"):
            return "limited", None, "gh not found"
        if gitops.git(folder, "remote", "get-url", "origin", verify=False).returncode != 0:
            return "limited", None, "no remote origin"
        branch = self.branch(package.id)
        environment = environment_build(["GH_TOKEN", "GITHUB_TOKEN", "SSH_AUTH_SOCK", "GIT_SSH_COMMAND"])
        high = process_execute(["git", *gitops.hardening(), "push", "-u", "origin", f"{branch}:{branch}"], folder, environment, 300)
        if high.code != 0:
            return "error", None, "branch could not be pushed: " + high.error.strip()[-300:]
        run = process_execute(
            ["gh", "pr", "create", "--draft", "--base", self.project.main_branch, "--head", branch,
             "--title", f"{package.id}: {package.story}"[:200], "--body", self.pr_text(package)],
            folder, environment, 300)
        if run.code != 0:
            return "error", None, run.error.strip()[-300:]
        return "ok", run.output.strip().splitlines()[-1] if run.output.strip() else None, ""

    def _human(self, package: Package, stage: Stage, folder: Path) -> str | RunResult:
        ps = self.package_state(package.id)
        reason = stage.hold or "human"
        if reason == "acceptance_confirm":
            if ps["state"] in STATES[2:]:
                return "next"
            return self.halt(package.id, reason, "; ".join(["acceptance passed, your confirmation is missing",
                                                            *self._not_run(package.id)]), "dirigent approve")
        if reason == "merge":
            if ps["merged"] or self._is_merged(package.id, folder):
                if not ps["merged"]:
                    self.e("merge_observed", package=package.id)
                return "next"
            text = "waits for your merge"
            if ps["pull_request"]:
                text += "; " + ci.text(self.ci_snapshot(package.id, folder))
            return self.halt(package.id, reason, text, "merge the pull request")
        # A stage of your own (such as a playtest) counts as done as soon as you
        # approved it after the package last reached it.
        reached = None
        for e in self.events():
            if e.get("package") != package.id:
                continue
            if e["kind"] == "stage_reached" and e.get("stage") == stage.name and not e.get("end"):
                reached = e["no"]
            elif e["kind"] == "approval" and e.get("reason") == reason and reached is not None and e["no"] > reached:
                return "next"
        text = stage.raw.get("text") or f"stage {stage.name} is yours"
        return self.halt(package.id, reason, text, stage.raw.get("needs") or "dirigent approve")

    def ci_snapshot(self, package_id: str, folder: Path | None = None) -> dict[str, Any]:
        """Reads the CI of the pull request (DI-67) and writes it to the journal when it has changed."""
        folder = folder or self.workdir(package_id)
        snapshot = ci.read(folder if folder.exists() else self.project.path, self.branch(package_id))
        previously = self.package_state(package_id)["ci"]
        if not previously or {k: previously.get(k) for k in ("result", "red", "open")} != \
                {k: snapshot.get(k) for k in ("result", "red", "open")}:
            self.e("ci_snapshot", package=package_id, **snapshot)
        return snapshot

    def _is_merged(self, package_id: str, folder: Path | None = None) -> bool:
        folder = folder or self.workdir(package_id)
        head = gitops.commit_of(self.project.path, self.branch(package_id))
        if not head:
            return False
        has_work = any(e["kind"] == "step_finished" and e.get("package") == package_id and e.get("commit")
                       for e in self.events())
        if not has_work:
            return False
        for target in (self.project.main_branch, f"origin/{self.project.main_branch}"):
            if gitops.commit_of(self.project.path, target) and gitops.is_contained(self.project.path, head, target):
                return True
        return False

    def approve(self, package_id: str, decision: str | None = None, origin: dict[str, Any] | None = None,
                  missing: str | None = None) -> str:
        ps = self.package_state(package_id)
        waits = ps.get("waits")
        if not waits:
            raise DirigentError(f"{package_id} is not waiting for you")
        reason = waits["reason"]
        if decision:
            # Old German decision words (kuerzen, weiter, teilweise …) keep working.
            key, equals, rest = decision.partition("=")
            decision = legacy.name(key) + equals + rest
        if decision == "partial":
            return self._partial_result(package_id, ps, missing, origin)
        data: dict[str, Any] = {"package": package_id, "reason": reason, "decision": decision}
        if origin:
            data["origin"] = origin
        folder = self.workdir(package_id)
        head = gitops.commit_of(folder) if folder.exists() else None
        if reason == "stop" and stop_active(self.project.name):
            raise DirigentError("The emergency stop is still active: first dirigent resume")
        if reason in ("acceptance_confirm", "merged_without_acceptance"):
            if not evidence_valid(ps["last_evidence"], head) and not ps["merged"]:
                raise DirigentError("The evidence does not apply to the current state; check again first (dirigent run)")
            self.e("approval", **data)
            self.e("state", package=package_id, state="accepted", commit=head)
            if ps["pull_request"] and shutil.which("gh"):
                process_execute(["gh", "pr", "ready", self.branch(package_id)], folder if folder.exists() else self.project.path,
                                   environment_build(["GH_TOKEN", "GITHUB_TOKEN"]), 120)
            return "accepted"
        if reason == "three_rounds":
            if not decision:
                raise DirigentError("After three rounds you need --decision shorten | criterion | executor=NAME | next")
            data["rounds_reset"] = True
            if decision in ("criterion", "shorten"):
                data["restart"] = True
            self.e("approval", **data)
            if data.get("restart"):
                self.e("stage_reached", package=package_id, stage=self._first_stage(package_id), round=0)
            return f"approved: {decision}"
        if reason == "check_changed":
            data["commit"] = head
            self.e("approval", **data)
            return "change to tests or check configuration approved"
        if reason in ("may_have_run", "external_effect"):
            data["steps_give_up"] = list(ps["open_steps"])
            self.e("approval", **data)
            for step in data["steps_give_up"]:
                self.e("step_finished", step=step, package=package_id, status="given_up",
                       reason=f"given up by you ({decision or 'without reason'})", free_of_cost=False)
            return "open steps given up"
        if reason == "backlog":
            data.update(block_lift=True, rounds_reset=True, restart=True)
            self.e("approval", **data)
            self.e("stage_reached", package=package_id, stage=self._first_stage(package_id), round=0)
            return "package starts again"
        if reason == "merge":
            if not self._is_merged(package_id):
                raise DirigentError("The branch is not yet contained in the main branch")
            self.e("approval", **data)
            self.e("merge_observed", package=package_id)
            return "merge confirmed"
        if reason == "tool_approval":
            self.e("approval", **data)
            return "tool approved"
        if reason == "usage_limit":
            if decision == "lift":
                usage_limit.lift()
            self.e("approval", **data)
            return "usage limits lifted" if decision == "lift" else "approved; if a limit still applies, the package waits again"
        self.e("approval", **data)
        return "approved"

    def _partial_result(self, package_id: str, ps: dict[str, Any], missing: str | None,
                      origin: dict[str, Any] | None) -> str:
        """Honest partial result (idea from openrig, sdlc-conventions A4): the package ends with what
        is delivered with evidence; what is missing is in a document with its reason and as a follow-up package
        in the backlog proposal. Rebuilding the missing part inside the package would be scope creep."""
        reason = ps["waits"]["reason"]
        if reason in ("stop", "budget", "merge", "acceptance_confirm", "merged_without_acceptance", "usage_limit"):
            raise DirigentError(f"With {reason} there is no partial result")
        if not missing or not missing.strip():
            raise DirigentError("A partial result needs --missing: what is not delivered and why (one point per line)")
        package = backlog_module.find(self.packages(), package_id)
        evidence = ps["last_evidence"] or {}
        absent = [z.strip(" -*\t") for z in missing.splitlines() if z.strip(" -*\t")]
        open_ = [b for b in ps["findings"].values() if b["status"] == "open"]
        work = self._work_paths(package_id)
        lines = [
            f"# Partial result {package_id}: {package.story}", "",
            "## Ordered (verbatim)", package.criteria_text, "",
            "## Delivered and how it is evidenced",
            f"- State: {ps['state'] or 'open'}; evidence gate: {evidence.get('result', 'not_checked')} for commit {evidence.get('commit', 'missing')}",
            f"- Branch: {self.branch(package_id)}",
        ]
        lines += [f"- changed: {p}" for p in work] or ["- no change in the work"]
        lines += ["", "## Not delivered and why"] + [f"- {z}" for z in absent]
        if ps["waits"].get("text"):
            lines += ["", f"Last hold ({reason}): {ps['waits']['text'][:1500]}"]
        lines += ["", "## What this result does not cover",
                   "Everything under “Not delivered”. The package carries this name only for what was delivered."]
        if open_:
            lines += ["", "## Open findings", findings_module.listing_text(open_)]
        lines += ["", "## Follow-up packages (proposal)"] + [f"- {package_id}-F{i}: {z}" for i, z in enumerate(absent, start=1)]
        path = self.project.store / "partial_results" / f"{_key_id(package_id)}.md"
        from .common import text_write

        text_write(path, "\n".join(lines) + "\n")
        file = str(path.relative_to(self.project.path)).replace("\\", "/")
        data: dict[str, Any] = {"package": package_id, "reason": reason, "decision": "partial"}
        if origin:
            data["origin"] = origin
        self.e("approval", **data)
        self.e("partial_result", package=package_id, file=file, missing=absent)
        for i, z in enumerate(absent, start=1):
            self.e("backlog_proposal", package=package_id, source=f"partial_result:{package_id}-F{i}", text=f"Follow-up package: {z}")
        self.e("stage_reached", package=package_id, stage=ps["stage"] or self.flow.stages[0].name, end=True)
        return f"partly completed; document {file}"

    def observe(self) -> list[str]:
        """Checks merges without confirmed acceptance (DI-05)."""
        messages = []
        for package_id, ps in self.state()["packages"].items():
            if ps["merged"] or not ps["pull_request"]:
                continue
            if (ps["waits"] or {}).get("reason") == "merge" and not self._is_merged(package_id):
                previously = (ps["ci"] or {}).get("result")
                snapshot = self.ci_snapshot(package_id)
                if snapshot["result"] == "failed" and previously != "failed":
                    messages.append(f"{package_id}: {ci.text(snapshot)}")
                    notification.hold(self, package_id, "merge", ci.text(snapshot), "repair the CI, then merge")
                continue
            if self._is_merged(package_id):
                self.e("merge_observed", package=package_id)
                if ps["state"] not in STATES[2:]:
                    self.e("state", package=package_id, state="integrated", commit=ps["state_commit"])
                    if not (ps["waits"] and ps["waits"]["reason"] == "merged_without_acceptance"):
                        self.e("hold", package=package_id, reason="merged_without_acceptance",
                               text="pull request merged, acceptance not confirmed", needs="dirigent approve")
                        notification.hold(self, package_id, "merged_without_acceptance",
                                                    "pull request merged, acceptance not confirmed", "dirigent approve")
                    messages.append(f"{package_id}: merged without confirmed acceptance")
        return messages
