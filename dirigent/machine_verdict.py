"""Judging stages: checkers, findings, rework and swarm.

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
from . import isolation, notification, gitops, envelope, net_guard, usage_limit, redact, swarm, guard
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


class VerdictMixin:
    """Mixin for ``Machine``; expects its attributes."""

    def _approval_since_stage(self, package_id: str, stage: str, reason: str) -> dict[str, Any] | None:
        """Your approval for ``reason`` after the package last reached the stage."""
        reached = None
        found = None
        for e in self.events():
            if e.get("package") != package_id:
                continue
            if e["kind"] == "stage_reached" and e.get("stage") == stage and not e.get("end"):
                reached, found = e["no"], None
            elif e["kind"] == "approval" and e.get("reason") == reason and reached is not None and e["no"] > reached:
                found = e
        return found

    def _rework(self, package: Package, check: str, text: str, target: str,
                     only_roles: list[str] | None = None) -> str | RunResult:
        if target == "halt":
            return self.halt(package.id, "verdict_halt", f"{check}: " + text[:800],
                             "decide: dirigent approve --decision next | repeat")
        if target == "backlog":
            self.e("blocked", package=package.id, reason="criterion wrong or unclear",
                   needs="change the criterion in the backlog, then dirigent approve")
            return self.halt(package.id, "backlog", "back to the backlog: " + text[:500], "change the criterion, then dirigent approve")
        so_far = self.package_state(package.id)["failures"].get(check, 0)
        if so_far + 1 > self.flow.max_rounds:
            return self.halt(package.id, "three_rounds",
                             f"{check}: failed after {self.flow.max_rounds} rounds",
                             "decide: --decision shorten | criterion | executor=NAME | next")
        self.e("rework", package=package.id, check=check, text=text[:20000], round=so_far + 1, only_roles=only_roles,
               target=target)
        return target

    def _verdict(self, run: str, package: Package, stage: Stage, folder: Path) -> str | RunResult:
        gate = self.flow.gates[stage.gate or stage.name]
        decided = self._approval_since_stage(package.id, stage.name, "verdict_halt")
        if decided and decided.get("decision") == "next":
            return "next"
        ps = self.package_state(package.id)
        forbidden: set[str] = set()
        other = stage.raw.get("other_model_as")
        if other:
            model = ps["models"].get(other)
            if not model:
                return self.halt(package.id, "not_evidenced",
                                 f"model of stage {other} is not recorded; the rule “{stage.name} never on the model of {other}” cannot be checked")
            forbidden.add(model)
        family = stage.raw.get("other_family_as")
        if family:
            model = ps["models"].get(family)
            if not model:
                return self.halt(package.id, "not_evidenced",
                                 f"model of stage {family} is not recorded; the rule “{stage.name} never from the "
                                 f"model family of {family}” cannot be checked")
            forbidden |= self.family(model)
        foreign_to = self.provider(model) if family else None
        roles = self.flow.roles_for(stage, self.strictness(stage.name))
        if family:
            reason = next(filter(None, (self.not_admitted(package, stage, r, model) for r in roles)), None)
            if reason:
                for role in roles:
                    if not self._skipped_reported(package.id, stage.name, role):
                        self.e("role_skipped", package=package.id, stage=stage.name, role=role, reason=reason, warning=True)
                return "next"
        nb = ps["rework"]
        if nb and nb.get("used_up") and nb.get("check") == stage.name and nb.get("only_roles"):
            roles = [r for r in roles if r in nb["only_roles"]]
        if len(roles) > 1:
            # DI-47: roles without anything to check drop out; at least one role always checks.
            paths = gitops.changed_files(folder, self.package_base(folder))
            stay = [r for r in roles if not self.flow.role_dropped(r, paths)] or roles[:1]
            for role in roles:
                if role not in stay and not self._skipped_reported(package.id, stage.name, role):
                    self.e("role_skipped", package=package.id, stage=stage.name, role=role,
                           reason="package changes only paths the role does not check")
            roles = stay
        completed = self._done_roles(package.id, stage.name)

        def reviewer(text: str) -> tuple[bool, str, dict[str, Any] | None]:
            data = json_block(text)
            if data is None:
                return False, "no JSON block with a verdict", None
            if data.get("verdict") == INCOMPLETE:
                # Missing information is no verdict on the work (idea from founder-skill).
                return True, "", data
            if data.get("verdict") not in gate["verdicts"]:
                return False, f"verdict {data.get('verdict')!r} not in the allowed list", None
            return True, "", data

        def valid(entry: dict[str, Any] | None) -> bool:
            analysis = (entry or {}).get("analysis")
            return bool(analysis) and analysis.get("verdict") != INCOMPLETE

        completed = {r: e for r, e in completed.items() if valid(e)}
        analyses: dict[str, dict[str, Any]] = {}
        open_ = [r for r in roles if not (r in completed and completed[r].get("analysis"))]
        parallel = self._parallel_first_attempts(run, package, stage, open_, folder, reviewer, forbidden, foreign_to)
        for role in roles:
            if role in completed and completed[role].get("analysis"):
                analyses[role] = completed[role]["analysis"]
                continue
            outcome = parallel.get(role)
            if outcome is not None and outcome.halt:
                return outcome.halt
            if outcome is None or outcome.status != "ok":
                outcome = self._step_with_fallback(run, package, stage, role, folder, None, reviewer=reviewer, forbidden=forbidden,
                                                   foreign_to=foreign_to)
            if outcome.halt:
                return outcome.halt
            if family and stage.raw.get("only_tier"):
                # DI-84: a program that silently took another model does not count as the second review.
                ran = ((outcome.result.reported if outcome.result else None) or {}).get("model")
                entry = self._entry_of(ran) if ran else None
                if ran and (entry is None or entry.tier != stage.raw["only_tier"] or entry.provider == foreign_to):
                    return self.halt(package.id, "not_evidenced",
                                     f"{stage.name} ran on {ran}; admitted is only a {stage.raw['only_tier']} model of another "
                                     f"provider than {foreign_to}", "check the executor or the catalog, then dirigent approve")
            if other:
                reported = (outcome.reported or {}).get("model")
                if not reported:
                    return self.halt(package.id, "not_evidenced",
                                     f"{stage.name}: reported model missing or different; rule “never on the model of {other}” cannot be checked")
                if any(models_equal(reported, v) for v in forbidden):
                    return self.halt(package.id, "not_evidenced", f"{stage.name} ran on the same model as {other} ({reported})")
            analyses[role] = outcome.analysis or {}
            if analyses[role].get("verdict") == INCOMPLETE:
                continue
            # Earlier open findings of this role count as fixed when it does not
            # report them again in the renewed check.
            reported_cases = {str(b.get("case", "")).strip() for b in (outcome.analysis or {}).get("findings") or [] if isinstance(b, dict)}
            for old in list(self.package_state(package.id)["findings"].values()):
                if old["role"] == role and old["status"] == "open" and old["case"] not in reported_cases:
                    self.e("finding_status", package=package.id, key_id=old["key_id"], status="fixed",
                           reason=f"not reported again by {role} after the rework")

        missing = {role: a for role, a in analyses.items() if a.get("verdict") == INCOMPLETE}
        if missing:
            listing = []
            for role, a in missing.items():
                specs = a.get("missing") or []
                specs = specs if isinstance(specs, list) else [specs]
                listing.append(f"{role}: " + ("; ".join(str(x) for x in specs) or "not named"))
            return self.halt(package.id, "incomplete", f"{stage.name}: checkers need information – " + " | ".join(listing),
                             "add the information (criteria, files), then dirigent approve; the stage checks again")
        new_findings = self._findings_capture(package, analyses)
        decision = gate.get("decision", "verdict")
        if decision == "findings":
            all_open = [b for b in self.package_state(package.id)["findings"].values() if b["status"] == "open"]
            block = findings_module.blocking(all_open, self.flow.cross_check(self.strictness(stage.name)))
            if block:
                verdict = gate["verdicts"][-1]
                target = gate["way_back"].get(verdict, "implementation")
                return self._rework(package, stage.name, "Blocking findings:\n" + findings_module.listing_text(block),
                                         target, only_roles=sorted({b["role"] for b in block}))
            for finding in new_findings:
                self.e("backlog_proposal", package=package.id, source=finding["key_id"],
                       text=f"{finding['kind']}: {finding['proposal'] or finding['case']}")
            return "next"
        verdicts = [a.get("verdict") for a in analyses.values()]
        allowed = gate["verdicts"]
        verdict = allowed[0] if verdicts and all(u == allowed[0] for u in verdicts) else None
        if verdict is None:
            for candidate in reversed(allowed[1:]):
                if candidate in verdicts:
                    verdict = candidate
                    break
        verdict = verdict or gate.get("seed_value") or allowed[-1]
        target = gate["way_back"].get(verdict, "halt")
        if target == "next":
            return "next"
        reasoning = "\n".join(
            f"- {role}: " + "; ".join(f"{k}: {v}" for k, v in (a.get("reasoning") or {}).items())
            for role, a in analyses.items()
        )
        return self._rework(package, stage.name, f"Verdict {verdict}.\n{reasoning}", target)

    def _swarm(self, run: str, package: Package, stage: Stage, folder: Path) -> str | RunResult:
        """The same question to many personas; the code counts (idea from founder-skill).

        Every persona is a reading step of its own with the id ``role#P001``.
        A broken or missing answer counts as absent and triggers no new
        attempt. Personas that already answered do not run again after a
        hold."""
        decided = self._approval_since_stage(package.id, stage.name, "verdict_halt")
        if decided and decided.get("decision") == "next":
            return "next"
        raw = stage.raw
        data = swarm.personas_load(raw, folder, self.flow.folder)
        seed = int(raw.get("seed", 1))
        personas = swarm.personas_draw(data, int(raw.get("count", 10)), seed)
        fields = {str(k): str(v) for k, v in (raw.get("fields") or {}).items()}
        if not fields or any(a not in swarm.FIELD_KINDS for a in fields.values()):
            raise DirigentError(f"swarm {stage.name}: fields needs kinds from {', '.join(swarm.FIELD_KINDS)}")
        roles = self.flow.roles_for(stage, self.strictness(stage.name))
        if not roles:
            raise DirigentError(f"swarm {stage.name}: no role")
        role = roles[0]

        def reviewer(text: str) -> tuple[bool, str, dict[str, Any] | None]:
            answer = json_block(text)
            ok, reason = swarm.answer_verify(answer, fields)
            # Always "ok": a broken answer is absent, not a failure of the step.
            return True, "", {"valid": ok, "reason": reason, "answer": answer if ok else None}

        completed = self._done_roles(package.id, stage.name)
        answers: dict[str, dict[str, Any] | None] = {}
        open_ = []
        for persona in personas:
            previously = completed.get(f"{role}#{persona['key_id']}")
            if previously:
                a = previously.get("analysis") or {}
                answers[persona["key_id"]] = a.get("answer") if a.get("valid") else None
            else:
                open_.append(persona)

        if open_:
            choice = self.choice(package, stage, role, forbidden=self._reserved_for_other(package, stage))
            entry = exe = None
            limited = []
            for candidate in choice.candidates:
                k_exe = self.directory.fetch(candidate.executor)
                if k_exe is None or not k_exe.available()[0]:
                    continue
                limit = usage_limit.active(candidate.executor)
                if limit:
                    limited.append(limit["until"])
                    continue
                entry, exe = candidate, k_exe
                break
            if entry is None:
                if limited:
                    return self.halt(package.id, "usage_limit", f"{stage.name}: all matching executors at their usage limit",
                                     "nothing; continues after the reset", until=min(limited))
                return RunResult("limited", f"{stage.name}/{role}: no executor available ({'; '.join(choice.notices)})", package.id)
            description = str(data.get("description") or "")
            question = str(raw.get("question") or "")
            limit_parallel = self._parallel_limit(stage)
            for start in range(0, len(open_), limit_parallel):
                part = open_[start:start + limit_parallel]
                prepared: dict[str, dict[str, Any]] = {}
                for persona in part:
                    v = self._step_prepare(run, package, stage, role, folder, entry, exe, choice, 1, None,
                                                  key_id=f"{role}#{persona['key_id']}",
                                                  extra=swarm.extra_text(persona, description, question, fields))
                    if isinstance(v, Outcome):
                        return v.halt or RunResult("waits", f"{stage.name}: {v.status}", package.id)
                    prepared[persona["key_id"]] = v
                if len(prepared) > 1:
                    with ThreadPoolExecutor(max_workers=limit_parallel, thread_name_prefix="dirigent-swarm") as pool:
                        future = {k: pool.submit(self._step_execute, v) for k, v in prepared.items()}
                        done = {k: z.result() for k, z in future.items()}
                else:
                    done = {k: self._step_execute(v) for k, v in prepared.items()}
                for key_id, v in prepared.items():
                    outcome = self._step_analyze(run, package, stage, f"{role}#{key_id}", folder, entry,
                                                      v["step"], v["base"], done[key_id], reviewer)
                    if outcome.halt:
                        return outcome.halt
                    if outcome.status == "usage_limit":
                        limit = usage_limit.active(entry.executor) or {}
                        return self.halt(package.id, "usage_limit",
                                         f"{stage.name}: {entry.executor} at the usage limit; answered personas stay",
                                         "nothing; continues after the reset", until=limit.get("until") or time_text())
                    a = outcome.analysis or {}
                    answers[key_id] = a.get("answer") if outcome.status == "ok" and a.get("valid") else None

        tally = swarm.tally(answers, fields, personas)
        ok, threshold_text = swarm.threshold_verify(tally, raw.get("threshold"))
        tally.update({"package": package.id, "stage": stage.name, "seed": seed, "threshold": raw.get("threshold"),
                            "threshold_reached": ok, "personas": personas, "notice": swarm.NOTICE})
        store = self.project.store / "swarm"
        root = f"{_key_id(package.id)}-{_key_id(stage.name)}"
        from .common import text_write

        text_write(store / f"{root}.json", swarm.as_json(tally))
        text_write(store / f"{root}.md", swarm.report(package.id, stage.name, tally, threshold_text, seed))
        file = str((store / f"{root}.md").relative_to(self.project.path)).replace("\\", "/")
        commit = None
        target_file = raw.get("result")
        if target_file:
            path = (folder / target_file).resolve()
            try:
                path.relative_to(folder.resolve())
            except ValueError as error:
                raise DirigentError(f"swarm {stage.name}: result {target_file!r} lies outside the working folder") from error
            if fits(str(target_file), self.locked()):
                raise DirigentError(f"swarm {stage.name}: result {target_file!r} lies in a locked path")
            text_write(path, swarm.as_json({k: v for k, v in tally.items() if k != "personas"}))
            commit = gitops.commit_all(folder, f"{package.id} {stage.name}: tally of the swarm")
        self.e("swarm", package=package.id, run=run, stage=stage.name, file=file, count=tally["count"],
               answers=tally["answers"], absent=tally["absent"], seed=seed,
               threshold_reached=ok, threshold_text=threshold_text, result=target_file, commit=commit)
        if tally["answers"] == 0:
            return self.halt(package.id, "swarm", f"{stage.name}: no valid answer from {tally['count']} personas",
                             "check question, fields or executor, then dirigent approve")
        if ok is False:
            return self._rework(package, stage.name, f"threshold missed: {threshold_text}. Report: {file}",
                                     str(raw.get("way_back") or "halt"))
        return "next"

    def _parallel_limit(self, stage: Stage) -> int:
        if not stage.raw.get("parallel"):
            return 1
        limit = int(self.settings.get("parallel", 3) or 1)
        if self.options.unattended and self._envelope is not None:
            limit = min(limit, int(self._envelope.get("parallel", 1) or 1))
        return max(1, limit)

    def _parallel_first_attempts(self, run, package, stage, roles, folder, reviewer, forbidden,
                                 foreign_to=None) -> dict[str, Outcome]:
        """First attempt of several reading roles at the same time.

        Preparing (envelope, budget, reservation, ``step_started``) and
        evaluating run one after the other in the main thread; only the executors work
        at the same time. An attempt that does not end ``ok`` then runs as
        before through attempts and fallback."""
        limit = self._parallel_limit(stage)
        if limit < 2 or len(roles) < 2 or stage.writing:
            return {}
        forbidden = set(forbidden or set()) | self._reserved_for_other(package, stage)
        prepared: dict[str, tuple[Any, Any]] = {}
        results: dict[str, Outcome] = {}
        for role in roles:
            choice = self.choice(package, stage, role, unsuccessful=0, forbidden=forbidden, foreign_to=foreign_to)
            for entry in choice.candidates:
                exe = self.directory.fetch(entry.executor)
                if exe is None or not exe.available()[0] or usage_limit.active(entry.executor):
                    continue
                if stage.raw.get("user_path") and not exe.can("write"):
                    continue
                v = self._step_prepare(run, package, stage, role, folder, entry, exe, choice, 0, None)
                if isinstance(v, Outcome):
                    results[role] = v
                else:
                    prepared[role] = (entry, v)
                break
            if role in results and results[role].halt:
                break
        if not prepared:
            return results
        with ThreadPoolExecutor(max_workers=limit, thread_name_prefix="dirigent-role") as pool:
            future = {role: pool.submit(self._step_execute, v) for role, (_, v) in prepared.items()}
            done = {role: z.result() for role, z in future.items()}
        for role, (entry, v) in prepared.items():
            results[role] = self._step_analyze(run, package, stage, role, folder, entry, v["step"],
                                                        v["base"], done[role], reviewer)
        self.e("notice", package=package.id, text=f"{stage.name}: {len(prepared)} roles at the same time ({', '.join(prepared)})")
        return results

    def _findings_capture(self, package: Package, analyses: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        present = len(self.package_state(package.id)["findings"])
        new = []
        for role, analysis in analyses.items():
            if analysis.get("_recorded"):
                continue
            for raw in analysis.get("findings") or []:
                present += 1
                finding, question = findings_module.verify(raw, role, present)
                if finding is None:
                    self.e("open_question", package=package.id, role=role, text=question)
                    continue
                finding["key_id"] = f"{finding['key_id']}-{present}" if finding["key_id"] in self.package_state(package.id)["findings"] else finding["key_id"]
                self.e("finding", package=package.id, finding=finding)
                new.append(finding)
        return new

    def _skipped_reported(self, package_id: str, stage: str, role: str) -> bool:
        reported = False
        for e in self.events():
            if e.get("package") != package_id or e.get("stage") != stage:
                continue
            if e["kind"] == "stage_reached":
                reported = False
            elif e["kind"] == "role_skipped" and e.get("role") == role:
                reported = True
        return reported

    def _done_roles(self, package_id: str, stage: str) -> dict[str, dict[str, Any]]:
        """Roles that already succeeded since the stage was last reached."""
        completed: dict[str, dict[str, Any]] = {}
        for e in self.events():
            if e.get("package") != package_id:
                continue
            if e["kind"] == "stage_reached" and e["stage"] == stage:
                completed = {}
            elif e["kind"] == "step_finished" and e.get("stage") == stage and e.get("status") == "ok" and e.get("role"):
                completed[e["role"]] = e
            elif e["kind"] == "variants" and e.get("stage") == stage:
                completed[e["role"]] = e
        return completed
