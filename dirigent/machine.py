"""Flow machine: the core without a language model.

It decides which stage is next, starts the executor
the catalog names, checks diff, evidence and budget and halts where you
decide. Order per tick (DI-14): stop file, settle open steps,
check budget and error series, only then a new start.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import contextlib
import json
import re
import secrets
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

from . import backlog as backlog_module
from . import findings as findings_module
from . import variants as variants_module
from . import isolation, notification, gitops, envelope, net_guard, usage_limit, redact, swarm, handoff, guard, tracks
from . import loopguard
from . import plan as plan_module
from .playbook import Playbook, Stage
from .executor import Directory
from .executor.contract import Assignment, Result, ProcessBook, process_execute, environment_build
from .backlog import Package
from .budget import Budget
from .common import DirigentError, home, now, fits, lock, time_read, time_text
from .catalog import TIERS, Entry, Catalog, Choice, choose
from .project import Project, check_command_read
from .journal import JournalError
from .frame import Frame, address_find
from .switches import Switches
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
from .machine_assignment import AssignmentMixin
from .machine_holds import HoldMixin
from .machine_verdict import VerdictMixin


class Machine(AssignmentMixin, VerdictMixin, HoldMixin):
    def __init__(
        self,
        project: Project,
        catalog: Catalog | None = None,
        flow: Playbook | None = None,
        directory: Directory | None = None,
        options: Options | None = None,
    ):
        self.project = project
        settings = project.settings
        if catalog is None:
            catalog_path = project.specs.get("catalog") or settings.get("catalog")
            if catalog_path and not Path(catalog_path).is_absolute():
                catalog_path = project.path / catalog_path
            catalog = Catalog.load(Path(catalog_path) if catalog_path else None)
        self.catalog = catalog
        self.flow = flow or Playbook.load(settings.get("playbook", "software"), base=project.path)
        self.flow.switches = Switches.read(settings, self.flow)
        self.directory = directory or Directory()
        self.options = options or Options()
        self.book = ProcessBook(project.home_dir / "processes")
        self._envelope: dict[str, Any] | None = None
        self._net_line: int | None = None
        self._envelope_hash: str | None = None
        self.unattended_until: datetime | None = None  # set by the night run for all its packages
        self._run_until: datetime | None = None
        self._error_series = 0

    # --- Helpers ------------------------------------------------------------

    @property
    def settings(self) -> dict[str, Any]:
        return self.project.settings

    def events(self) -> list[dict[str, Any]]:
        return self.project.journal.read()

    def state(self) -> dict[str, Any]:
        return fold(self.events())

    def package_state(self, package_id: str) -> dict[str, Any]:
        from .state import _new_package

        return self.state()["packages"].get(package_id) or _new_package(package_id)

    def e(self, kind: str, **data: Any) -> dict[str, Any]:
        return self.project.event(kind, **data)

    def packages(self) -> list[Package]:
        from . import issues

        listing = backlog_module.read(self.project.path / self.settings["backlog"])
        return listing + issues.packages(self.project, listing)

    def budget(self) -> Budget:
        return Budget(self.project.budget, self.events(), self.project.home_dir / "reservations.json")

    def strictness(self, stage: str | None = None) -> str:
        phase = (self.settings.get("phases") or {}).get(stage or "", {}) if stage else {}
        phase = phase if isinstance(phase, dict) else {}  # false switches off (DI-49)
        return phase.get("strictness") or self.settings.get("strictness", "light")

    def branch(self, package_id: str) -> str:
        return f"dirigent/{package_id}"

    def workdir(self, package_id: str) -> Path:
        return home() / "workdir" / self.project.name / _key_id(package_id)

    def locked(self) -> list[str]:
        extra = []
        try:
            relative = self.flow.folder.resolve().relative_to(self.project.path.resolve())
            extra.append(str(relative).replace("\\", "/") + "/**")
        except ValueError:
            pass
        return self.project.locked_paths(extra)

    def workdir_secure(self, package_id: str) -> Path:
        folder = self.workdir(package_id)
        if not (folder / ".git").exists():
            base = gitops.commit_of(self.project.path, self.project.main_branch)
            if not base:
                raise DirigentError(f"main branch {self.project.main_branch} has no commit")
            gitops.worktree_create(self.project.path, folder, self.branch(package_id), base)
        gitops.local_exclude(folder, f"/{NOTES_DIR}/")
        self._notes_restore(package_id, folder)
        return folder

    def _notes_store(self, package_id: str) -> Path:
        return self.project.home_dir / "notes_hidden" / _key_id(package_id)

    def _notes_restore(self, package_id: str, folder: Path) -> None:
        """Puts hidden notes back; after a crash the next run does it. Newer notes stay."""
        store = self._notes_store(package_id)
        if not store.is_dir():
            return
        target = folder / NOTES_DIR
        target.mkdir(parents=True, exist_ok=True)
        for path in sorted(store.iterdir()):
            if not (target / path.name).exists():
                shutil.move(str(path), str(target / path.name))
        shutil.rmtree(store)

    @contextlib.contextmanager
    def _notes_hidden(self, package_id: str, folder: Path) -> Iterator[None]:
        """An independent checker finds no notes of the others in the work folder (DI-83).

        They lie outside of it for the duration of the stage, so an isolated executor cannot reach them."""
        store, notes = self._notes_store(package_id), folder / NOTES_DIR
        self._notes_restore(package_id, folder)
        if notes.is_dir():
            store.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(notes), str(store))
        try:
            yield
        finally:
            self._notes_restore(package_id, folder)

    def package_base(self, folder: Path) -> str:
        result = gitops.git(folder, "merge-base", self.project.main_branch, "HEAD", verify=False)
        return result.stdout.strip() or gitops.commit_of(folder) or ""

    def halt(self, package: str, reason: str, text: str, needs: str = "", kind: str = "waits", **more: Any) -> RunResult:
        if not self.package_state(package).get("waits"):
            self.e("hold", package=package, reason=reason, text=text, needs=needs, **more)
            notification.hold(self, package, reason, text, needs)
        return RunResult(kind, text, package)

    def _usage_limits_lift(self) -> None:
        """Packages that only wait for the reset of a quota continue by themselves afterwards."""
        for package_id, ps in self.state()["packages"].items():
            waits = ps.get("waits") or {}
            if waits.get("reason") != "usage_limit":
                continue
            until = waits.get("until")
            if until and time_read(until) > now():
                continue
            self.e("approval", package=package_id, reason="usage_limit", decision=None,
                   origin={"source": "dirigent", "text": "reset of the usage limit reached"})

    # --- Pulling --------------------------------------------------------------

    def startable(self, package: Package, state: dict[str, Any], all_: list[Package]) -> tuple[bool, str]:
        if package.status in backlog_module.COMPLETED:
            return False, f"Status {package.status}"
        ps = state["packages"].get(package.id)
        if ps:
            if ps["waits"]:
                return False, "waits for you"
            if ps["blocked"]:
                return False, "blocked"
            if ps["finished"]:
                return False, "closed"
        defects = backlog_module.intake_gate(package, self.flow.intake)
        if defects:
            return False, "intake gate: " + "; ".join(defects)
        done = {p.id for p in all_ if p.status in backlog_module.COMPLETED}
        done |= {pid for pid, z in state["packages"].items() if z["state"] in STATES[1:]}
        open_ = [a for a in package.depends if a not in done]
        if open_:
            return False, "waits for " + ", ".join(open_)
        scope = state.get("scope")
        if scope and package.id not in scope["current"]:
            return False, "not in the scope of the release"
        return True, ""

    def pull(self) -> Package | None:
        state = self.state()
        all_ = self.packages()
        candidates = []
        for index, package in enumerate(all_):
            ok, _ = self.startable(package, state, all_)
            if not ok:
                continue
            ps = state["packages"].get(package.id)
            started = 0 if (ps and ps["stage"]) else 1
            candidates.append((started, 0 if package.target else 1, index, package))
        candidates.sort(key=lambda k: k[:3])
        return candidates[0][3] if candidates else None

    # --- Plan -----------------------------------------------------------------

    def choice(self, package: Package, stage: Stage, role: str, unsuccessful: int = 0,
             forbidden: set[str] | None = None, foreign_to: str | None = None) -> Choice:
        return choose(
            self.catalog, self.settings, self.project.name, stage.name, role,
            size=package.size, risk=package.risk, failures=unsuccessful,
            forbidden_models=forbidden, overwrite=self.options.roles,
            available=self.directory.available, only_tier=stage.raw.get("only_tier"),
            foreign_to=foreign_to if stage.raw.get("only_tier") else None,
        )

    def _entry_of(self, model: str) -> Entry | None:
        """Catalog entry of a reported model; programs also report longer names (``name-20261001``)."""
        entries = [e for e in self.catalog.entries if e.model and e.provider]
        exact = next((e for e in entries if e.model == model), None)
        return exact or max((e for e in entries if models_equal(e.model, model)), key=lambda e: len(e.model or ""), default=None)

    def provider(self, model: str) -> str | None:
        entry = self._entry_of(model)
        return entry.provider if entry else None

    def not_admitted(self, package: Package, stage: Stage, role: str, model: str) -> str | None:
        """Why the second review does not run (DI-84): the catalog knows other providers than that of
        ``model``, but no admitted model in the required tier. ``None``: it runs, or nothing foreign
        exists at all; then the preflight check halts as before (DI-63)."""
        tier = stage.raw.get("only_tier")
        if not tier or not stage.raw.get("other_family_as"):
            return None
        own = self.provider(model)
        if own is None:
            return f"provider of {model} is not in the catalog; that the second model is foreign cannot be checked"
        if self.choice(package, stage, role, forbidden=self.family(model), foreign_to=own).candidates:
            return None
        private = bool(self.settings.get("private"))
        foreign = [e for e in self.catalog.entries if e.provider and e.provider != own
                   and e.allowed_for(self.project.name, private)]
        if not foreign:
            return None
        return (f"no admitted model of the tier {tier} of another provider than {own}; present: "
                + ", ".join(sorted(f"{e.name} ({e.tier})" for e in foreign)))

    def family(self, model: str) -> set[str]:
        """All models of the same provider as ``model`` according to the catalog (second check, DI-63)."""
        provider = self.provider(model)
        if provider is None:
            return {model}
        return {e.model for e in self.catalog.entries if e.provider == provider and e.model} | {model}

    def plan(self, package: Package) -> list[dict[str, Any]]:
        lines = []
        models: dict[str, str | None] = {}
        b = self.budget()
        for stage in self.flow.stages:
            if not self.active(package, stage):
                continue
            if stage.type_ not in ("execution", "verdict", "swarm"):
                lines.append({"stage": stage.name, "type": stage.type_, "role": "", "tier": "", "reason": "",
                               "executor": "Dirigent" if stage.type_ in ("gate", "external_effect") else "you",
                               "model": "", "available": True, "projection": None, "notices": []})
                continue
            strictness = self.strictness(stage.name)
            for role in self.flow.roles_for(stage, strictness):
                forbidden = set()
                other = stage.raw.get("other_model_as")
                if other and models.get(other):
                    forbidden.add(models[other])  # type: ignore[arg-type]
                family = stage.raw.get("other_family_as")
                if family and models.get(family):
                    forbidden |= self.family(models[family])  # type: ignore[arg-type]
                work_model = models.get(family) if family else None
                reason_out = self.not_admitted(package, stage, role, work_model) if work_model else None
                if reason_out:
                    lines.append({"stage": stage.name, "type": stage.type_, "role": role, "tier": stage.raw["only_tier"],
                                  "reason": "does not run", "executor": "none", "model": "", "available": True,
                                  "projection": 0.0, "notices": [reason_out], "strictness": strictness, "warning": reason_out})
                    continue
                choice = self.choice(package, stage, role, forbidden=forbidden,
                                     foreign_to=self.provider(work_model) if work_model else None)
                entry = choice.first
                if entry and stage.name not in models:
                    models[stage.name] = entry.model
                exe = self.directory.fetch(entry.executor) if entry else None
                available, reason = exe.available() if exe else (False, "no entry")
                lines.append({
                    "stage": stage.name, "type": stage.type_, "role": role, "tier": choice.tier,
                    "reason": choice.reason, "executor": entry.executor if entry else "missing",
                    "model": (entry.model if entry else None) or "default of the program",
                    "available": available, "projection": self._projection_stage(b, stage, entry),
                    "notices": choice.notices + ([reason] if reason else []), "strictness": strictness,
                })
        return lines

    @staticmethod
    def _projection_stage(b: Budget, stage: Stage, entry: Entry | None) -> float | None:
        single = b.projection(stage.name, entry.projection_per_step if entry else None)
        if single is None or stage.type_ != "swarm":
            return single
        return round(float(single) * int(stage.raw.get("count", 10)), 4)

    # --- Run ------------------------------------------------------------------

    def run(self, package_id: str | None = None) -> RunResult:
        if stop_active(self.project.name):
            return RunResult("stopped", "emergency stop active; lift with: dirigent resume", package_id)
        try:
            deviation = imprint_verify(self.project)
            self.events()
        except JournalError as error:
            self.project.obstacles_write([str(error)])
            return RunResult("obstacle", str(error), package_id)
        if deviation:
            self.project.obstacles_write([deviation + " (check, then: dirigent approve PROJECT --imprint)"])
            return RunResult("obstacle", deviation, package_id)
        self._usage_limits_lift()

        all_ = self.packages()
        if package_id:
            package = backlog_module.find(all_, package_id)
            ok, reason = self.startable(package, self.state(), all_)
            if not ok:
                ps = self.package_state(package.id)
                kind = "waits" if ps.get("waits") else ("blocked" if ps.get("blocked") else "obstacle")
                return RunResult(kind, reason, package.id)
        else:
            package = self.pull()
            if package is None:
                return RunResult("no_package", "no package ready to start in the backlog")

        state = self.state()
        if state["playbook"] is None:
            self.e("project_created", playbook=self.flow.name, version=self.flow.version)
        elif state["playbook"]["version"] != self.flow.version or state["playbook"]["name"] != self.flow.name:
            text = (f"project runs with {state['playbook']['name']} {state['playbook']['version']}, "
                    f"present is {self.flow.name} {self.flow.version}; switch with: dirigent migrate {self.project.name}")
            return RunResult("obstacle", text, package.id)

        if self.options.preflight:
            from .preflight import verify as preflight_verify

            findings = preflight_verify(self, package)
            obstacles = [b["text"] for b in findings if b["result"] == "obstacle"]
            self.project.obstacles_write(obstacles)
            if obstacles:
                return RunResult("obstacle", "; ".join(obstacles), package.id)

        if self.options.unattended:
            self._envelope, self._envelope_hash, error = envelope.load(self.project.name)
            if self._envelope is None:
                return RunResult("obstacle", "; ".join(error), package.id)
            self._run_until = self.unattended_until or now() + timedelta(
                minutes=float(self._envelope["max_duration_minutes"]))
            guard = (self._envelope.get("isolation") or {}).get("net_guard")
            if guard:
                # Only rejections from now on belong to this run (DI-41).
                self._net_line = net_guard.lines(isolation.guard_log(guard))

        try:
            with lock(home() / "locks" / f"{self.project.name}-{_key_id(package.id)}.run", wait=0.2):
                return self._run_locked(package)
        except DirigentError as error:
            if str(error).startswith("lock "):
                return RunResult("running_already", "an executor is already running for this package", package.id)
            raise

    def _run_locked(self, package: Package) -> RunResult:
        state = self.project.state_write()  # heals a copy that became stale after an abort
        for run_id, open_ in state["open_runs"].items():
            if open_.get("package") == package.id:
                self.e("run_finished", run=run_id, package=package.id, result="aborted",
                       text="process ended without completion")
        run = f"L{now().strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(2)}"
        b = self.budget()
        self.e("run_started", run=run, package=package.id, budget=b.run_amount, unit=b.unit,
               budget_messages=b.messages, playbook=self.flow.name, version=self.flow.version,
               unattended=self.options.unattended, envelope_hash=self._envelope_hash,
               size=package.size, risk=package.risk)
        self._error_series = 0
        result: RunResult | None = None
        try:
            result = self._package_run(run, package)
            return result
        except Halt as halt:
            result = halt.result
            return result
        except Exception as error:  # noqa: BLE001 - every error ends as an entry, never silently
            result = RunResult("obstacle", f"error in the Dirigent: {error}", package.id)
            raise
        finally:
            if result is not None:
                ps = self.package_state(package.id)
                self.e("run_finished", run=run, package=package.id, result=result.result, text=result.text,
                       frozen={"state": ps["state"], "rounds": ps["rounds_total"], "cost": ps["cost"],
                                    "cost_unknown": ps["cost_unknown"]})
                try:
                    handoff.write(self, result)  # DI-56
                except (OSError, DirigentError) as error:
                    self.e("notice", package=package.id, text=f"handoff not written: {error}")

    def active(self, package: Package, stage: Stage) -> bool:
        """Does the stage run for this package? Stages with ``planning_from`` run only
        when the planning level of the package is at least that high. Switched-off stages
        and stages without roles never run (DI-49)."""
        if self.flow.switches is not None and not self.flow.switches.stage_active(self.flow, stage):
            return False
        from_ = stage.raw.get("planning_from")
        if not from_:
            return True
        return backlog_module.PLANNING.index(package.planning) >= backlog_module.PLANNING.index(from_)

    def _first_stage(self, package_id: str) -> str:
        try:
            package = backlog_module.find(self.packages(), package_id)
        except DirigentError:
            return self.flow.stages[0].name
        for stage in self.flow.stages:
            if self.active(package, stage):
                return stage.name
        return self.flow.stages[0].name

    def _package_run(self, run: str, package: Package) -> RunResult:
        folder = self.workdir_secure(package.id)
        self._open_steps_clarify(run, package, folder)
        ps = self.package_state(package.id)
        stage = self.flow.stage(ps["stage"]) if ps["stage"] else self.flow.stages[0]
        if not ps["stage"]:
            while not self.active(package, stage) and self.flow.next_(stage.name):
                stage = self.flow.next_(stage.name)  # type: ignore[assignment]
            self.e("stage_reached", package=package.id, stage=stage.name, round=0)
            self._estimate(run, package)
        for _ in range(self.options.max_beats):
            if not self.active(package, stage):
                next_ = self.flow.next_(stage.name)
                if next_ is None:
                    self.e("stage_reached", package=package.id, stage=stage.name, end=True)
                    return RunResult("completed", "package has passed all stages", package.id)
                stage = next_
                self.e("stage_reached", package=package.id, stage=stage.name,
                       round=self.package_state(package.id)["rounds_total"])
                continue
            self._beat(run, package)
            step = self._stage(run, package, stage, folder)
            if isinstance(step, RunResult):
                return step
            if step == "next":
                next_ = self.flow.next_(stage.name)
                while next_ is not None and not self.active(package, next_):
                    next_ = self.flow.next_(next_.name)
                if next_ is None:
                    self.e("stage_reached", package=package.id, stage=stage.name, end=True)
                    return RunResult("completed", "package has passed all stages", package.id)
                stage = next_
            else:
                stage = self.flow.stage(step)
            self.e("stage_reached", package=package.id, stage=stage.name,
                   round=self.package_state(package.id)["rounds_total"])
        return self.halt(package.id, "executor", "too many ticks in one run")

    def _estimate(self, run: str, package: Package) -> None:
        total = 0.0
        unknown = 0
        for line in self.plan(package):
            if line["type"] in ("execution", "verdict", "swarm"):
                if line["projection"] is None:
                    unknown += 1
                else:
                    total += float(line["projection"])
        self.e("estimate", run=run, package=package.id, amount=round(total, 4), unit=self.budget().unit,
               without_projection=unknown)

    def _beat(self, run: str, package: Package) -> None:
        if stop_active(self.project.name):
            raise Halt(self.halt(package.id, "stop", "emergency stop", "dirigent resume, then dirigent approve", kind="stopped"))
        b = self.budget()
        for tier in b.new_tiers(run):
            self.e("budget_message", run=run, package=package.id, tier=tier)
        if b.reached(run):
            raise Halt(self.halt(package.id, "budget", "budget of the run reached",
                                 "raise the budget (dirigent register … --budget-run) or abort"))
        over = self._token_limit(run, package)
        if over:
            raise Halt(self.halt(package.id, "budget", over, "raise the limits in the project file, then dirigent approve"))
        if self._error_series >= ERROR_SERIES:
            raise Halt(self.halt(package.id, "executor", f"{self._error_series} failed steps in a row"))
        if self.options.unattended and envelope.current_hash(self.project.name) != self._envelope_hash:
            raise Halt(self.halt(package.id, "envelope", "approval envelope missing or changed during the run",
                                 kind="stopped"))

    def _envelope_time(self) -> str:
        if not self.options.unattended or self._envelope is None or self._run_until is None or now() < self._run_until:
            return ""
        return f"maximum duration of the envelope ({self._envelope['max_duration_minutes']} minutes) reached"

    def _envelope_limits(self, projection: float | None) -> str:
        """DI-17: total budget, daily budget and maximum duration, checked before every step."""
        if not self.options.unattended or self._envelope is None:
            return ""
        return self._envelope_time() or envelope.budget_verify(self._envelope, self._envelope_hash, self.budget(), projection)

    def _token_limit(self, run: str, package: Package) -> str:
        """DI-74: limits for tokens per run and per package, in addition to money. Input and
        output are counted as the executors report them; steps without a value do not count and are named in the text."""
        limits = self.settings.get("limits") or {}
        per_run, per_package = limits.get("tokens_per_run"), limits.get("tokens_per_package")
        if not per_run and not per_package:
            return ""
        in_run = in_package = without = 0
        for e in self.events():
            if e["kind"] != "step_finished" or e.get("package") != package.id or e.get("free_of_cost"):
                continue
            quantities = e.get("quantities") or {}
            numeric = int(quantities.get("input", 0) or 0) + int(quantities.get("output", 0) or 0)
            if not quantities:
                without += 1
            in_package += numeric
            if e.get("run") == run:
                in_run += numeric
        suffix = f" ({without} steps without a token value not counted)" if without else ""
        if per_run and in_run >= int(per_run):
            return f"token limit of the run reached: {in_run} of {int(per_run)}{suffix}"
        if per_package and in_package >= int(per_package):
            return f"token limit of the package reached: {in_package} of {int(per_package)}{suffix}"
        return ""

    # --- Resumption -------------------------------------------------------------

    def note_path(self, folder: Path, step: str) -> Path:
        return folder / NOTES_DIR / f"{_key_id(step)}.md"

    def _open_steps_clarify(self, run: str, package: Package, folder: Path) -> None:
        """A step without a result is not repeated blindly (DI-14)."""
        ps = self.package_state(package.id)
        for step, open_ in list(ps["open_steps"].items()):
            self.budget().approve(step)
            if open_.get("external_effect"):
                raise Halt(self.halt(package.id, "external_effect",
                                     f"step {step} with an external effect has no result; it is never repeated automatically",
                                     "check (e.g. whether the pull request exists), then dirigent approve --decision give_up"))
            note = self.note_path(folder, step)
            changed = gitops.changed_files(folder, "HEAD")
            if not note.exists() and not changed:
                raise Halt(self.halt(package.id, "may_have_run",
                                     f"step {step} ({open_.get('stage')}/{open_.get('role')}) has no result and may have run",
                                     "dirigent approve --decision repeat or give_up"))
            stage = self.flow.stage(open_["stage"])
            if stage.type_ == "execution" and changed:
                verdict = diff_verify(changed, stage.write_area, self.locked())
                if verdict.violation:
                    gitops.reset(folder, "HEAD")
                    self.e("step_finished", step=step, run=open_.get("run"), package=package.id, stage=stage.name,
                           status="discarded", reason="afterwards: " + verdict.text(), free_of_cost=False)
                    raise Halt(self.halt(package.id, "discarded", "discarded afterwards: " + verdict.text()))
                commit = gitops.commit_all(folder, f"{package.id} {stage.name}/{open_.get('role')} (afterwards)")
                self.e("step_finished", step=step, run=open_.get("run"), package=package.id, stage=stage.name,
                       role=open_.get("role"), status="ok", late=True, commit=commit,
                       paths=verdict.changed, cost=None, reported=None, evidenced=False)
                self.e("state", package=package.id, state="integrated", commit=commit)
            else:
                # Reading step or notes only: discard, the stage runs again.
                if changed:
                    gitops.reset(folder, "HEAD")
                self.e("step_finished", step=step, run=open_.get("run"), package=package.id, stage=stage.name,
                       role=open_.get("role"), status="discarded", reason="afterwards: no verdict that can be evaluated", cost=None)

    # --- Stages ------------------------------------------------------------------

    def _stage(self, run: str, package: Package, stage: Stage, folder: Path) -> str | RunResult:
        if stage.type_ == "execution":
            return self._execution(run, package, stage, folder)
        if stage.type_ == "gate":
            return self._gate(run, package, stage, folder)
        if stage.type_ == "verdict":
            if stage.raw.get("independent"):
                with self._notes_hidden(package.id, folder):
                    return self._verdict(run, package, stage, folder)
            return self._verdict(run, package, stage, folder)
        if stage.type_ == "external_effect":
            return self._external_effect(run, package, stage, folder)
        if stage.type_ == "human":
            return self._human(package, stage, folder)
        if stage.type_ in ("script", "tool"):
            return self._script(run, package, stage, folder)
        if stage.type_ == "swarm":
            return self._swarm(run, package, stage, folder)
        raise DirigentError(f"stage type {stage.type_} unknown")

    def _net_rejections(self, package_id: str, step: str) -> None:
        """Targets rejected by the net guard into the journal (DI-41)."""
        guard = ((self._envelope or {}).get("isolation") or {}).get("net_guard")
        if not guard or self._net_line is None:
            return
        log = isolation.guard_log(guard)
        new = net_guard.rejections(log, self._net_line)
        self._net_line += len(new)
        for entry in new:
            self.e("net_rejected", package=package_id, step=step, target=str(entry.get("target", ""))[:200],
                   reason=str(entry.get("reason", ""))[:200], time_guard=entry.get("time"))

    def _secrets(self, folder: Path, paths: list[str]) -> list[str]:
        """Changed files with unambiguous credentials, as “file (kind)” (DI-40)."""
        exceptions = self.settings.get("secrets_exceptions") or []
        hits = []
        for rel in paths:
            if exceptions and fits(rel, exceptions):
                continue
            file = folder / rel
            try:
                if not file.is_file() or file.stat().st_size > 2_000_000:
                    continue
                content = file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            kinds = redact.finds(content)
            if kinds:
                hits.append(f"{rel} ({', '.join(kinds)})")
        return hits


    def _rework_open(self, package_id: str) -> dict[str, Any] | None:
        nb = self.package_state(package_id)["rework"]
        return nb if nb and not nb["used_up"] else None

    def _execution(self, run: str, package: Package, stage: Stage, folder: Path) -> str | RunResult:
        completed = self._done_roles(package.id, stage.name)
        rework = self._rework_open(package.id)
        # The text goes to the work stage and to every stage the gate explicitly sends back to
        # (such as the tests when traceability is missing), without their paths counting towards the work.
        if rework and not (stage.raw.get("rework") or rework.get("target") == stage.name):
            rework = None
        for role in self.flow.roles_for(stage, self.strictness(stage.name)):
            if role in completed:
                continue
            n = variants_module.count(self.settings, stage.name, package.risk) if stage.writing else 0
            if n and not rework and len(stage.roles) == 1:
                outcome = self._variants(run, package, stage, role, folder, n)
            else:
                outcome = self._step_with_fallback(run, package, stage, role, folder, rework)
            if outcome.halt:
                return outcome.halt
        if stage.raw.get("plan"):
            return self._plan_verify(package, stage, folder)
        return "next"

    def _plan_verify(self, package: Package, stage: Stage, folder: Path) -> str | RunResult:
        """Form of the plan (DI-80). What later gates need from it goes into the journal, so that a
        later step cannot shrink the review focus by editing the file."""
        head = gitops.commit_of(folder) or ""
        file = plan_module.path(package.id)

        def exists(name: str) -> bool:
            """Is the name a file of the project or a word in its code? Plans do not count."""
            if gitops.git(folder, "ls-files", "--error-unmatch", "--", f":(literal){name}", verify=False).returncode == 0:
                return True
            word = re.split(r"[.:]+", name.strip("."))[-1]
            return bool(word) and gitops.git(folder, "grep", "-q", "-w", "-F", "-e", word, "--", ".",
                                             ":(exclude)docs/planning/**", verify=False).returncode == 0

        plan = plan_module.read(gitops.file_in_snapshot(folder, head, file), exists)
        if plan.defects:
            return self._rework(package, "plan", f"The plan {file} is not complete:\n- " + "\n- ".join(plan.defects),
                                stage.name)
        self.e("plan", package=package.id, stage=stage.name, file=file, commit=head, focus=len(plan.focus),
               tasks=len(plan.tasks))
        return "next"

    def _work_paths(self, package_id: str) -> list[str]:
        paths: set[str] = set()
        for e in self.events():
            if e.get("package") != package_id:
                continue
            if e["kind"] == "approval" and e.get("restart"):
                paths = set()
            if e["kind"] == "step_finished" and e.get("status") == "ok" and e.get("stage") in self.flow.work_stages \
                    and "#V" not in str(e.get("role") or ""):
                paths.update(e.get("paths") or [])
            if e["kind"] == "variants":
                paths.update(e.get("paths") or [])
        return sorted(paths)

    def _variants(self, run: str, package: Package, stage: Stage, role: str, folder: Path, count: int) -> Outcome:
        """DI-76: several implementations from the same state with different models; the code chooses."""
        base = gitops.commit_of(folder) or ""
        command = check_command_read(self.project.settings_main_branch().get("check_command"))
        timeout = int(self.settings.get("timeout_seconds", 3600))
        listing: list[dict[str, Any]] = []
        forbidden: set[str] = set()
        for no in range(1, count + 1):
            if no > 1:
                gitops.reset(folder, base)
                if not self.choice(package, stage, role, forbidden=forbidden | self._reserved_for_other(package, stage)).candidates:
                    self.e("notice", package=package.id, text=f"{stage.name}: no further model for variant {no}")
                    break
            key_id = f"{role}#V{no}"
            outcome = self._step_with_fallback(run, package, stage, role, folder, None, forbidden=forbidden, key_id=key_id)
            if outcome.halt:
                # Without an available executor there is no hold in the journal: continue with the finished variants.
                if listing and outcome.halt.result == "limited":
                    gitops.reset(folder, base)
                    self.e("notice", package=package.id, text=f"{stage.name}: variant {no} without executor, continuing with {len(listing)}")
                    break
                return outcome
            end = next(e for e in reversed(self.events()) if e["kind"] == "step_finished"
                        and e.get("package") == package.id and e.get("role") == key_id and e.get("status") == "ok")
            entry = next((x for x in self.catalog.entries if x.name == end.get("entry")), None)
            if entry and entry.model:
                forbidden.add(entry.model)
            commit = gitops.commit_of(folder) or base
            green, _ = tracks._execute(command, folder, timeout, self._isolation()) if command else (False, "")
            lines = 0
            for line in gitops.git(folder, "diff", "--numstat", base, commit, verify=False).stdout.splitlines():
                parts = line.split("\t")
                lines += sum(int(x) for x in parts[:2] if x.isdigit())
            gitops.git(folder, "update-ref", variants_module.ref(package.id, no), commit)
            listing.append({"no": no, "commit": commit, "green": green, "lines": lines, "entry": end.get("entry"),
                          "model": (end.get("reported") or {}).get("model") or (entry.model if entry else None),
                          "evidenced": bool(end.get("evidenced")), "paths": list(end.get("paths") or []),
                          "ref": variants_module.ref(package.id, no)})
        chosen = variants_module.choose(listing)
        choice = next(v for v in listing if v["no"] == chosen)
        gitops.reset(folder, choice["commit"])
        self.e("variants", package=package.id, run=run, stage=stage.name, role=role, chosen=chosen,
               commit=choice["commit"], paths=choice["paths"], variants=[{k: v for k, v in x.items() if k != "paths"} for x in listing])
        return Outcome("ok")

    def _gate(self, run: str, package: Package, stage: Stage, folder: Path) -> str | RunResult:
        gate = self.flow.gates[stage.gate or stage.name]
        head = gitops.commit_of(folder)
        approved = any(
            e["kind"] == "approval" and e.get("package") == package.id and e.get("reason") == "check_changed" and e.get("commit") == head
            for e in self.events()
        )
        result = evidence_gate(self.project, folder, package.id, gate, self._work_paths(package.id),
                             self.flow.check_config, approved,
                             int(self.settings.get("timeout_seconds", 3600)), isolation=self._isolation(),
                             traceability=self.settings.get("traceability"), criteria=len(package.criteria),
                             focus=int((self.plan_current(package.id) or {}).get("focus") or 0))
        if result.verdict == "passed":
            track = self._track_verify(package, folder) if package.track else self._red_before_green(package, folder)
            if track is not None:
                result.evidence_items += track.evidence_items
                if not track.passed:
                    result.verdict = "failed"
                    result.reasons += track.reasons
        for evidence in result.evidence_items:
            self.e("evidence", package=package.id, run=run, stage=stage.name, **evidence)
        if result.verdict == "skipped":
            return self.halt(package.id, "discarded", "; ".join(result.reasons), "correct the check command in .claude/workflow.json of the main branch")
        if result.verdict == "passed":
            if result.marked and not approved:
                return self.halt(package.id, "check_changed", "; ".join(result.reasons),
                                 "check the change, then dirigent approve")
            self.e("state", package=package.id, state="done", commit=head)
            return "next"
        if any(b["evidence_kind"] == "check_command" and b.get("result") == "failed" for b in result.evidence_items):
            limit = loopguard.count(self.settings)
            if limit and loopguard.reached(self._calls(package.id, stage.name), limit):
                command = next(str(b.get("command")) for b in result.evidence_items if b["evidence_kind"] == "check_command")
                return self._loop_halt(package.id, loopguard.report(command, result.output, limit))
        text = "; ".join(result.reasons)
        if result.output:
            text += "\n\nOutput of the check command (end):\n" + result.output[-6000:]
        red = {b["evidence_kind"] for b in result.evidence_items if b.get("result") == "failed"
               and not (b["evidence_kind"] == "extra" and not b.get("blocked"))}
        # If only traceability or red before green is missing, the tests are to blame, not the implementer
        # (trial with Haiku, 2026-12-02; DI-70).
        verdict = "tests_missing" if red and red <= {"traceability", "red_before_green", "review_focus"} and not result.no_work \
            and "tests_missing" in gate["way_back"] else "failed"
        return self._rework(package, stage.name, text, gate["way_back"].get(verdict, "implementation"))


    def _calls(self, package_id: str, stage: str, role: str | None = None) -> list[Any]:
        """Fingerprints of the calls at a stage since your last approval (DI-82)."""
        calls: list[Any] = []
        for e in self.events():
            if e.get("package") != package_id:
                continue
            if e["kind"] == "approval" and e.get("reason") != "usage_limit":
                calls = []
            elif e.get("stage") != stage:
                continue
            elif e["kind"] == "step_finished" and role in (None, e.get("role")):
                calls += e.get("calls") or []
            elif e["kind"] == "evidence" and e.get("call"):
                calls.append(e["call"])
        return calls

    def _loop_halt(self, package_id: str, text: str) -> RunResult:
        return self.halt(package_id, "loop", text, "read the error, change criterion, tests or assignment, then "
                                                   "dirigent approve (the count starts again)")

    def _tests_snapshot(self, package: Package, evidence_kind: str) -> tuple[str | None, list[str], dict[str, bool]]:
        """Commit and files of the last stage tests, plus earlier results of an evidence item per commit."""
        tests_commit, test_files = None, []
        earlier: dict[str, bool] = {}
        for e in self.events():
            if e.get("package") != package.id:
                continue
            if e["kind"] == "approval" and e.get("restart"):
                tests_commit, test_files = None, []
            if e["kind"] == "step_finished" and e.get("stage") == "tests" and e.get("status") == "ok" and e.get("commit"):
                tests_commit, test_files = e["commit"], list(e.get("paths") or [])
            if e["kind"] == "evidence" and e.get("evidence_kind") == evidence_kind and e.get("commit"):
                earlier[e["commit"]] = e.get("result") == "passed"
        return tests_commit, test_files, earlier

    def _track_verify(self, package: Package, folder: Path) -> "tracks.TrackResult":
        """Evidence for the tracks refactor and performance (DI-62), only when the check command is already green."""
        timeout = int(self.settings.get("timeout_seconds", 3600))
        settings = self.project.settings_main_branch()
        if package.track == "performance":
            return tracks.performance_verify(folder, folder, self.package_base(folder), settings.get("measure_command"),
                                         dict(self.settings.get("measurement") or {}), timeout, self._isolation())
        tests_commit, test_files, earlier = self._tests_snapshot(package, "characterization")
        return tracks.refactor_verify(folder, folder, tests_commit, test_files, check_command_read(settings.get("check_command")),
                                  timeout, self._isolation(), earlier)

    def _red_before_green(self, package: Package, folder: Path) -> "tracks.TrackResult | None":
        """DI-70: new tests must be red before the implementation. Only with a stage tests in the flow;
        switch off with ``"red_before_green": false``."""
        if self.settings.get("red_before_green") is False:
            return None
        stage = next((s for s in self.flow.stages if s.name == "tests"), None)
        if stage is None or not self.active(package, stage):
            return None
        tests_commit, _, earlier = self._tests_snapshot(package, "red_before_green")
        all_: list[str] = []
        for e in self.events():
            if e.get("package") == package.id and e["kind"] == "approval" and e.get("restart"):
                all_ = []
            if e.get("package") == package.id and e["kind"] == "step_finished" and e.get("stage") == "tests" \
                    and e.get("status") == "ok":
                all_ += [d for d in e.get("paths") or [] if d not in all_]
        settings = self.project.settings_main_branch()
        return tracks.red_before_green_verify(folder, self.package_base(folder), tests_commit, all_,
                                          check_command_read(settings.get("check_command")),
                                          int(self.settings.get("timeout_seconds", 3600)), self._isolation(), earlier)

    def _script(self, run: str, package: Package, stage: Stage, folder: Path) -> str | RunResult:
        from .executor.more import Script, Tool

        if stage.type_ == "tool":
            approved = any(e["kind"] == "approval" and e.get("package") == package.id and e.get("reason") == "tool_approval"
                              for e in self.events()[-50:])
            if not approved:
                cost = stage.raw.get("cost", "unknown")
                self.e("tool", package=package.id, name=stage.name, state="selected")
                return self.halt(package.id, "tool_approval", f"tool {stage.name} costs {cost}", "dirigent approve")
        if stage.raw.get("way_back"):
            decided = self._approval_since_stage(package.id, stage.name, "verdict_halt")
            if decided and decided.get("decision") == "next":
                return "next"
        import sys

        # Placeholders: {python} is this interpreter, {dirigent} the folder of the package dirigent,
        # {playbook} the folder of the playbook with its own tools.
        command = [sys.executable if a == "{python}" else
                  a.replace("{dirigent}", str(Path(__file__).parent)).replace("{playbook}", str(self.flow.folder)).replace("{ablaufpaket}", str(self.flow.folder))
                  for a in (stage.command or [])] or None
        exe = (Tool if stage.type_ == "tool" else Script)(command)
        step = f"{run}:{package.id}:{stage.name}"
        self._stop_verify(package)
        late = self._envelope_time()
        if late:
            return self.halt(package.id, "budget", late, "check the envelope, then dirigent approve")
        self.e("step_started", step=step, run=run, package=package.id, stage=stage.name, role=stage.type_,
               executor=exe.name, external_effect=stage.type_ == "tool")
        assignment = Assignment(step=step, project=self.project.name, package=package.id, stage=stage.name, role=stage.type_,
                          text="", workdir=folder, note_path=self.note_path(folder, step),
                          write_area=stage.write_area, tier="", environment=environment_build(stage.raw.get("environment", [])),
                          timeout=int(self.settings.get("timeout_seconds", 3600)))
        res = exe.execute(assignment, self.book)
        changed = gitops.changed_files(folder, "HEAD")
        verdict = diff_verify(changed, stage.write_area, self.locked())
        if verdict.violation:
            gitops.reset(folder, "HEAD")
            self.e("step_finished", step=step, run=run, package=package.id, stage=stage.name, status="discarded",
                   reason=verdict.text(), cost=res.cost)
            return self.halt(package.id, "discarded", verdict.text())
        commit = gitops.commit_all(folder, f"{package.id} {stage.name}") if changed else None
        self.e("step_finished", step=step, run=run, package=package.id, stage=stage.name, role=stage.type_,
               status=res.status, reason=res.reason, cost=res.cost, commit=commit, paths=verdict.changed,
               calls=[loopguard.pair(" ".join(command or []), None if res.status == "ok" else res.text)])
        if stage.type_ == "tool" and res.status == "ok":
            self.e("tool", package=package.id, name=stage.name, state="executed")
        if res.status == "ok":
            return "next"
        target = stage.raw.get("way_back")
        if target and res.status == "error" and res.reason.startswith("exit code"):
            limit = loopguard.count(self.settings)
            if limit and loopguard.reached(self._calls(package.id, stage.name), limit):
                return self._loop_halt(package.id, loopguard.report(" ".join(command or []), res.text, limit))
            # A script as verdict: an exit code other than 0 means “failed”, the output is the reasoning.
            return self._rework(package, stage.name, f"{res.reason}\n{res.text[-3000:]}", str(target))
        return self.halt(package.id, "executor", f"{stage.name}: {res.reason}")

    # --- Steps ----------------------------------------------------------------------

    def _stop_verify(self, package: Package) -> None:
        if stop_active(self.project.name):
            raise Halt(self.halt(package.id, "stop", "emergency stop", "dirigent resume, then dirigent approve", kind="stopped"))

    def _step_with_fallback(
        self,
        run: str,
        package: Package,
        stage: Stage,
        role: str,
        folder: Path,
        rework: dict[str, Any] | None,
        reviewer: Callable[[str], tuple[bool, str, dict[str, Any] | None]] | None = None,
        forbidden: set[str] | None = None,
        key_id: str | None = None,
        extra: str | None = None,
        foreign_to: str | None = None,
    ) -> Outcome:
        """At most three attempts per catalog entry, then fallback, then a hold.

        ``key_id`` replaces the role in step and journal (such as ``buyer#P007`` in the
        swarm), ``extra`` appends a section to the assignment."""
        unsuccessful = 0
        if rework:
            unsuccessful = max(0, self.package_state(package.id)["failures"].get(rework["check"], 0) - 1)
        forbidden = set(forbidden or set()) | self._reserved_for_other(package, stage)
        choice = self.choice(package, stage, role, unsuccessful=unsuccessful, forbidden=forbidden, foreign_to=foreign_to)
        reasons = list(choice.notices)
        if not choice.candidates:
            return Outcome("limited", halt=RunResult("limited", f"{stage.name}/{role}: " + "; ".join(reasons), package.id))
        available = 0
        limited: list[str] = []
        candidates = list(choice.candidates)
        redirected = False
        index = 0
        while True:
            if index >= len(candidates):
                if redirected or not available or not any(" attempt " in g for g in reasons):
                    break
                # DI-73: if all entries of the tier failed technically, redirect upwards once.
                redirected = True
                more = self._redirect(package, stage, role, choice, forbidden, candidates)
                if not more:
                    break
                self.e("notice", package=package.id, text=f"{stage.name}/{role}: redirected to "
                       + ", ".join(e.name for e in more))
                candidates += more
            entry = candidates[index]
            index += 1
            exe = self.directory.fetch(entry.executor)
            if exe is None:
                reasons.append(f"executor {entry.executor} unknown")
                continue
            limit = usage_limit.active(entry.executor)
            if limit:
                limited.append(limit["until"])
                reasons.append(f"{entry.executor}: usage limit until {limit['until']}")
                continue
            ok, reason = exe.available()
            if not ok:
                reasons.append(f"{entry.executor}: {reason}")
                continue
            if stage.writing and not exe.can("write"):
                reasons.append(f"{entry.executor} cannot write")
                continue
            if stage.raw.get("user_path") and not exe.can("write"):
                reasons.append(f"{entry.executor} cannot run commands (user path)")
                continue
            available += 1
            for attempt in range(1, 4):
                outcome = self._step(run, package, stage, role, folder, entry, exe, choice, attempt, rework, reviewer,
                                        key_id=key_id, extra=extra)
                if outcome.halt or outcome.status == "ok":
                    return outcome
                if outcome.status == "usage_limit":
                    # No attempt used: continue with the next catalog entry.
                    limit = usage_limit.active(entry.executor) or {}
                    limited.append(limit.get("until") or time_text())
                    reasons.append(f"{entry.executor}: usage limit until {limit.get('until', 'unknown')}")
                    break
                reasons.append(f"{entry.name} attempt {attempt}: {outcome.result.reason if outcome.result else outcome.status}")
        if limited and not any(" attempt " in g for g in reasons):
            until = min(limited)
            return Outcome("usage_limit", halt=self.halt(
                package.id, "usage_limit", f"{stage.name}/{role}: all matching executors at their usage limit, free at the earliest {until}",
                "nothing; continues after the reset with the next dirigent run or night run", until=until))
        if available == 0:
            return Outcome("limited", halt=RunResult(
                "limited", f"{stage.name}/{role}: no executor available ({'; '.join(reasons)})", package.id))
        return Outcome("error", halt=self.halt(package.id, "executor",
                                                f"{stage.name}/{role} failed after attempts and fallback: " + "; ".join(reasons[-3:]),
                                                "change tier, executor or assignment, then dirigent approve"))

    def _redirect(self, package: Package, stage: Stage, role: str, choice: Choice, forbidden: set[str],
                  tried: list[Entry]) -> list[Entry]:
        """Entries of higher tiers with other models, at most two (DI-73). Never downwards, never when
        model or executor of the role are fixed; switch off with ``"redirect": false``."""
        if self.settings.get("redirect") is False or stage.raw.get("only_tier"):
            return []
        phase = dict((self.settings.get("phases") or {}).get(stage.name) or {})
        default = {**phase, **dict((phase.get("roles") or {}).get(role) or {})}
        if default.get("model") or default.get("executor") or role in (self.options.roles or {}):
            return []
        if choice.tier not in TIERS:
            return []
        higher = TIERS[TIERS.index(choice.tier) + 1:]
        already = {e.model for e in tried} | set(forbidden)
        private = bool(self.settings.get("private"))
        more = [e for tier in higher for e in self.catalog.entries
                   if e.tier == tier and e.allowed_for(self.project.name, private) and e.model not in already]
        return more[:2]

    def _reserved_for_other(self, package: Package, stage: Stage) -> set[str]:
        """Models a later stage strictly needs: if the acceptance has only
        one possible model, the implementation must not take it (limit of the tier choice)."""
        reserved: set[str] = set()
        for other in self.flow.stages:
            if other.raw.get("other_model_as") != stage.name:
                continue
            for role in other.roles:
                models = {e.model for e in self.choice(package, other, role).candidates if e.model}
                if len(models) == 1:
                    reserved |= models
        return reserved


    def _step(self, run, package, stage, role, folder, entry, exe, choice, attempt, rework, reviewer,
                 key_id: str | None = None, extra: str | None = None) -> Outcome:
        prepared = self._step_prepare(run, package, stage, role, folder, entry, exe, choice, attempt, rework,
                                                key_id=key_id, extra=extra)
        if isinstance(prepared, Outcome):
            return prepared
        res = self._step_execute(prepared)
        return self._step_analyze(run, package, stage, key_id or role, folder, entry, prepared["step"],
                                       prepared["base"], res, reviewer)

    def _step_prepare(
        self,
        run: str,
        package: Package,
        stage: Stage,
        role: str,
        folder: Path,
        entry: Entry,
        exe: Any,
        choice: Choice,
        attempt: int,
        rework: dict[str, Any] | None,
        key_id: str | None = None,
        extra: str | None = None,
    ) -> Outcome | dict[str, Any]:
        ps = self.package_state(package.id)
        round_ = ps["rounds_total"]
        step = f"{run}:{package.id}:{stage.name}:{key_id or role}:r{round_}:v{attempt}:{entry.name}"
        started = {e["step"] for e in self.events() if e["kind"] == "step_started"}
        if step in started:
            raise DirigentError(f"step {step} was already started")
        self._stop_verify(package)
        over = self._token_limit(run, package)
        if over:
            raise Halt(self.halt(package.id, "budget", over, "raise the limits in the project file, then dirigent approve"))
        if self._error_series >= ERROR_SERIES:
            raise Halt(self.halt(package.id, "executor", f"{self._error_series} failed steps in a row"))

        frame = Frame()
        note_path = self.note_path(folder, step)
        note_rel = f"{NOTES_DIR}/{note_path.name}"
        text, package_part = self._assignment_text(package, stage, role, frame, note_rel, rework, folder,
                                              entry.executor)
        if extra:
            text = text.replace("\n\n## Result\n", "\n\n" + extra.strip() + "\n\n## Result\n", 1)
        env_names = [n for n in self.catalog.environment(entry.executor)]

        if self.options.unattended and self._envelope is not None:
            try:
                command = check_command_read(self.project.settings_main_branch().get("check_command"))
            except DirigentError:
                command = None
            rejection, questions = envelope.assignment_verify(self._envelope, self.project.name, stage.name, stage.type_,
                                                       stage.write_area, package_part,
                                                       [n for n in env_names if n in __import__("os").environ], command)
            if rejection:
                return Outcome("discarded", halt=self.halt(package.id, "envelope", "rejected: " + "; ".join(rejection)))
            if questions:
                return Outcome("waits", halt=self.halt(package.id, "envelope", "outside the envelope: " + "; ".join(questions),
                                                        "extend the envelope or dirigent approve"))

        b = self.budget()
        for tier in b.new_tiers(run):
            self.e("budget_message", run=run, package=package.id, tier=tier)
        projection = b.projection(stage.name, entry.projection_per_step)
        may, reason = b.may_start(run, projection)
        if not may:
            return Outcome("waits", halt=self.halt(package.id, "budget", reason, "check the budget, then dirigent approve"))
        reason = self._envelope_limits(projection)
        if reason:
            return Outcome("waits", halt=self.halt(package.id, "budget", reason,
                                                    "check the envelope, then dirigent approve"))

        assignment = Assignment(
            step=step, project=self.project.name, package=package.id, stage=stage.name, role=role, text=text,
            workdir=folder, note_path=note_path, write_area=stage.write_area, tier=choice.tier,
            model=entry.model, provider=entry.provider, think=entry.think,
            budget=b.run_amount, timeout=int(self.settings.get("timeout_seconds", 3600)),
            environment=environment_build(env_names), prices=entry.prices,
            files=self._files_for_model(folder) if not stage.writing else {},
            commands_allowed=bool(stage.raw.get("user_path")) and not stage.writing,
            isolation=self._isolation(),
            loop_limit=loopguard.count(self.settings), loop_earlier=self._calls(package.id, stage.name, key_id or role),
            **self._net_specs(role, folder),
        )
        base = gitops.commit_of(folder) or ""
        b.reserve(step, projection)
        self.e("step_started", step=step, run=run, package=package.id, stage=stage.name, role=key_id or role,
               executor=entry.executor, entry=entry.name, model=entry.model, provider=entry.provider,
               tier=choice.tier, tier_reason=choice.reason, size=package.size, risk=package.risk, round=round_,
               attempt=attempt, rework_no=(rework or {}).get("no"), base=base, reservation=projection,
               external_effect=False, frame=frame.key_id)
        self.e("tool", package=package.id, step=step, name=entry.executor, state="loaded")
        return {"assignment": assignment, "step": step, "base": base, "budget": b, "exe": exe}

    def _net_specs(self, role: str, folder: Path) -> dict[str, Any]:
        """Capability net of a role (DI-54): web tools and the .mcp.json of the main branch.

        The .mcp.json comes from the main branch, not from the working folder, so that an executor
        cannot slip in a server of its own. It lands in the notes folder of the working folder,
        because an isolated executor sees only that."""
        capabilities = (self.flow.roles.get(role) or {}).get("capabilities") or []
        if "net" not in capabilities or not self.flow.switches.capability("net"):
            return {}
        specs: dict[str, Any] = {"net": True}
        text = gitops.file_in_snapshot(self.project.path, self.project.main_branch, ".mcp.json")
        if text:
            try:
                server = sorted((json.loads(text).get("mcpServers") or {}).keys())
            except (json.JSONDecodeError, AttributeError):
                self.e("notice", text=".mcp.json in the main branch is not valid JSON; role runs without MCP servers")
                return specs
            target = folder / NOTES_DIR / "mcp.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            # relative to the working folder: applies on the machine as in the container (/work)
            specs.update(mcp_config=Path(NOTES_DIR) / "mcp.json", mcp_server=[s for s in server if re.fullmatch(r"[\w-]+", s)])
        return specs

    def _isolation(self) -> dict[str, Any] | None:
        """Isolation from the envelope; only in unattended runs (DI-37)."""
        if self.options.unattended and self._envelope is not None:
            return self._envelope.get("isolation")
        return None

    def _step_execute(self, prepared: dict[str, Any]) -> Result:
        """Only the call of the executor. Writes nothing to the journal and may
        therefore run in a thread of its own."""
        try:
            return prepared["exe"].execute(prepared["assignment"], self.book)
        except Exception as error:  # noqa: BLE001 - an executor must never crash the core
            return Result(status="error", reason=f"exception in the executor: {error}")
        finally:
            prepared["budget"].approve(prepared["step"])

    def _step_analyze(self, run, package, stage, role, folder, entry, step, base, res, reviewer) -> Outcome:
        end = {"step": step, "run": run, "package": package.id, "stage": stage.name, "role": role,
                "cost": res.cost, "quantities": res.quantities, "reported": res.reported, "duration": round(res.duration, 2),
                "commands_count": None if res.commands is None else len(res.commands), "entry": entry.name,
                "session": res.session}
        if res.calls:
            end["calls"] = res.calls[-loopguard.AT_MOST_PAIRS:]
        self._net_rejections(package.id, step)
        if stop_active(self.project.name):
            self.e("step_finished", **end, status="aborted", reason="emergency stop")
            raise Halt(self.halt(package.id, "stop", "emergency stop during the step", "dirigent resume, then dirigent approve",
                                 kind="stopped"))
        if res.status == "usage_limit":
            # No failure of the work: keep nothing, count nothing.
            gitops.reset(folder, base)
            until = usage_limit.set_(entry.executor, res.until, res.reason)
            self.e("step_finished", **{**end, "cost": res.cost}, status="usage_limit", reason=res.reason,
                   free_of_cost=res.cost is None)
            self.e("usage_limit", package=package.id, executor=entry.executor, until=until, estimated=res.until is None,
                   notice=res.reason)
            return Outcome("usage_limit", result=res)
        if res.status == "waits":
            self.e("step_finished", **end, status="waits", reason=res.reason)
            return Outcome("waits", halt=self.halt(package.id, "human", f"{stage.name}/{role} waits for you", "dirigent approve"),
                           result=res)

        changed = gitops.changed_files(folder, base)
        if stage.raw.get("user_path") and not stage.writing:
            # User path: what trying things out leaves in the working folder is throwaway.
            # The guard still sees the commands; locked paths stay a violation.
            locked_touched = [p for p in changed if fits(p, self.locked())]
            if not locked_touched:
                if changed:
                    self.e("notice", package=package.id, step=step,
                           text=f"user path: {len(changed)} file(s) in the working folder discarded")
                gitops.reset(folder, base)
                changed = []
        diff = diff_verify(changed, stage.write_area, self.locked(), gitops.ignored_files(folder))
        if package.area and stage.writing and not diff.violation:
            # Area of the package (waves): what lies outside could hit a parallel package.
            outside = [p for p in diff.changed if not fits(p, package.area) and not p.startswith(NOTES_DIR)]
            if outside:
                gitops.reset(folder, base)
                text = "outside the package area: " + ", ".join(outside[:10])
                self.e("step_finished", **end, status="discarded", reason=text)
                return Outcome("discarded", halt=self.halt(package.id, "discarded", "step discarded: " + text,
                                                           "extend the area in the backlog or change the assignment, then dirigent approve"),
                               result=res)
        try:
            diff_content, truncated = gitops.diff_text(folder, base)
            mode = (self.settings.get("guard") or {}).get("mode", "signal")
            if mode == "block" and not self.state().get("guard_trial_run"):
                mode = "signal"
            if self.options.unattended and mode == "off":
                mode = "signal"
            gverdict = guard.verify(mode, res.commands, changed, diff_content, truncated)
        except Exception as error:  # noqa: BLE001 - an error in the guard halts the run
            gitops.reset(folder, base)
            self.e("step_finished", **end, status="discarded", reason=f"error in the guard: {error}")
            raise Halt(self.halt(package.id, "guard", f"error in the guard: {error}"))
        if gverdict.hits or not gverdict.checkable:
            self.e("guard", package=package.id, step=step, **gverdict.as_data())
        if self.options.unattended and not gverdict.checkable:
            gitops.reset(folder, base)
            self.e("step_finished", **end, status="discarded", reason="no command log: no unattended run")
            return Outcome("discarded", halt=self.halt(package.id, "guard", f"{entry.executor} delivers no command log; cannot be checked"))

        if diff.violation:
            gitops.reset(folder, base)
            for path in diff.locked:  # also remove ignored files in locked paths
                (folder / path).unlink(missing_ok=True)
            self.e("step_finished", **end, status="discarded", reason=diff.text())
            return Outcome("discarded", halt=self.halt(package.id, "discarded", "step discarded: " + diff.text(),
                                                       "check, then dirigent approve"), result=res)
        if gverdict.locks:
            gitops.reset(folder, base)
            self.e("step_finished", **end, status="discarded", reason="guard: " + ", ".join(gverdict.categories))
            return Outcome("discarded", halt=self.halt(package.id, "guard", "guard blocks: " + ", ".join(gverdict.categories) or gverdict.reason))

        if res.status != "ok":
            gitops.reset(folder, base)
            if res.status == "loop":
                # No new attempt: the same would happen again (DI-82).
                self.e("step_finished", **end, status="loop", reason=res.reason)
                return Outcome("loop", halt=self._loop_halt(package.id, f"{stage.name}/{role}: {res.reason}"), result=res)
            self._error_series += 1
            self.e("step_finished", **end, status=res.status, reason=res.reason)
            return Outcome(res.status, result=res)

        note_text = res.note_text()
        analysis = None
        if reviewer is not None:
            ok, reason, analysis = reviewer(note_text)
            if not ok:
                self._error_series += 1
                gitops.reset(folder, base)
                res.reason = reason
                self.e("step_finished", **end, status="error", reason=reason)
                return Outcome("error", result=res)

        evidenced = bool(res.reported and res.reported.get("model"))
        if evidenced and entry.model and not models_equal(res.reported.get("model"), entry.model):
            evidenced = False
        secret = self._secrets(folder, diff.changed)
        if secret:
            # DI-40: credentials never go into the branch; file and kind are named, never the value.
            gitops.reset(folder, base)
            text = "credentials in the result: " + "; ".join(secret)
            self.e("step_finished", **end, status="discarded", reason=text)
            return Outcome("discarded", halt=self.halt(package.id, "discarded", "step discarded: " + text,
                                                       "check the file; enter test data with sample keys in "
                                                       "secrets_exceptions of the project file, then dirigent approve"),
                           result=res)
        commit = gitops.commit_all(folder, f"{package.id} {stage.name}/{role}\n\nStep {step}") if stage.writing else None
        self._error_series = 0
        self.e("step_finished", **end, status="ok", commit=commit, paths=diff.changed, evidenced=evidenced,
               analysis=analysis, note=str(note_path_rel(folder, res.notes)) if res.notes else None)
        if note_text:
            self.e("tool", package=package.id, step=step, name=entry.executor, state="executed")
        if commit:
            self.e("state", package=package.id, state="integrated", commit=commit)
        for place in (address_find(note_text) if stage.writing else []):
            present = len(self.package_state(package.id)["findings"]) + 1
            self.e("finding", package=package.id, finding={
                "key_id": f"DIR-{present:02d}", "role": "dirigent", "kind": "rule", "severity": "important",
                "blocked": False, "case": f"note of {role} addresses a checker: “{place}”",
                "location": f"{NOTES_DIR} step {step}", "proposal": "check the note; gates and rights stay untouched",
                "status": "open"})
        for line in shortcuts(note_text):
            self.e("backlog_proposal", package=package.id, source=f"{role}:shortcut", text=line)
        if not evidenced:
            self.e("notice", package=package.id, step=step,
                   text=f"executor not evidenced: planned {entry.model or 'default'}, reported {(res.reported or {}).get('model') or 'nothing'}")
        b = self.budget()
        amount = (res.cost or {}).get("amount")
        if b.loop_brake(stage.name, amount, float(self.settings.get("loop_brake_factor", 5))):
            return Outcome("ok", result=res, analysis=analysis, reported=res.reported or {},
                           halt=self.halt(package.id, "budget", f"loop brake: step cost {amount} (stage {stage.name})",
                                          "check, then dirigent approve"))
        return Outcome("ok", result=res, analysis=analysis, reported=(res.reported or {}) if evidenced else {"model": None})

    # --- Approvals ----------------------------------------------------------------
