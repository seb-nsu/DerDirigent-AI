"""Command line of the Dirigent."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

from . import __version__, cleanup, report, board, gitops, retro, control, stop, comparison, contract_matrix, guard
from .playbook import Playbook
from .backlog import find
from .common import DirigentError, home, now, text_write
from .machine import Machine, Options
from .project import Project, register, directory
from .mirror import mirror_build
from .state import STATES_HUMAN


def _machine(name: str, **options) -> Machine:
    return Machine(Project.load(name), options=Options(**options))


def _all_projects(names: list[str] | None) -> list[Project]:
    if names:
        return [Project.load(n) for n in names]
    return [Project.load(n) for n in directory()]


def _roles(values: list[str] | None) -> dict[str, str]:
    roles = {}
    for value in values or []:
        if "=" not in value:
            raise DirigentError(f"--role expects ROLE=MODEL, not {value!r}")
        role, model = value.split("=", 1)
        roles[role.strip()] = model.strip()
    return roles


# --- Commands ------------------------------------------------------------------


def b_register(a) -> int:
    budget = None
    if a.budget_run is not None or a.budget_month is not None:
        budget = {"run": a.budget_run, "month": a.budget_month, "unit": a.unit}
    register(a.name, Path(a.path), budget)
    if a.catalog:
        from .common import json_write
        from .project import directory_path

        data = directory()
        data[a.name]["catalog"] = str(Path(a.catalog).resolve())
        json_write(directory_path(), data)
    print(f"{a.name} registered: {Path(a.path).resolve()}")
    return 0


def b_status(a) -> int:
    projects = _all_projects(a.projects)
    if not projects:
        print("No projects registered. Register with: dirigent register NAME PATH")
        return 0
    for project in projects:
        machine = Machine(project)
        for message in machine.observe():
            print(f"  ! {message}")
        print("\n".join(report.status_lines(machine)))
    return 0


def b_idea(a) -> int:
    project = Project.load(a.project)
    slug = re.sub(r"[^a-z0-9]+", "-", a.text.lower())[:40].strip("-") or "idea"
    path = project.path / "docs" / "ideas" / f"{now().date().isoformat()}-{slug}.md"
    text_write(path, f"# Idea\n\n{a.text}\n\n## Open questions\n\n## Sources (Q-)\n\n## Assumptions (A-)\n")
    project.event("idea", file=str(path.relative_to(project.path)).replace("\\", "/"), text=a.text[:500])
    print(f"Idea file: {path}")
    if a.open_:
        assignment = (f"Exploration for the idea in {path.relative_to(project.path)}. Clarify the open questions with me, "
                   "mark statements with a source as Q- and assumptions as A-.")
        return subprocess.call([a.open_, assignment], cwd=project.path)
    print("Exploration in conversation: dirigent idea … --open claude (or another agent program)")
    return 0


def b_ready(a) -> int:
    machine = _machine(a.project)
    package = find(machine.packages(), a.package) if a.package else machine.pull()
    lines, obstacles = control.preflight_lines(machine, package, check_command=not a.without_check_command)
    print("\n".join(lines))
    return 0 if not obstacles else 2


def b_plan(a) -> int:
    machine = _machine(a.project, roles=_roles(a.role))
    package = find(machine.packages(), a.package)
    print("\n".join(control.plan_lines(machine, package)))
    return 0


def b_run(a) -> int:
    machine = _machine(a.project, roles=_roles(a.role), unattended=a.unattended, preflight=not a.without_preflight)
    result = machine.run(a.package)
    print(result)
    return 0 if result.result in ("completed", "waits", "no_package") else 2


def b_wave(a) -> int:
    from . import wave

    machine = _machine(a.project)
    packages, skipped = wave.select(machine, a.packages)
    for line in skipped:
        print(f"skipped: {line}")
    if not packages:
        print("no wave: no package ready to start with its own area")
        return 0
    print("Wave: " + ", ".join(f"{p.id} ({', '.join(p.area)})" for p in packages))
    extra = (["--unattended"] if a.unattended else []) + (["--without-preflight"] if a.without_preflight else [])
    results = wave.start(machine, packages, extra)
    for package_id, e in results.items():
        print(f"{package_id}: return code {e['code']} {e['output']}")
    return 0 if all(e["code"] == 0 for e in results.values()) else 2


def b_remind(a) -> int:
    from . import notification

    lines = []
    for project in _all_projects(a.projects):
        lines += notification.remind(Machine(project))
    print("\n".join(lines) if lines else "no reminder due")
    return 0


def b_approve(a) -> int:
    machine = _machine(a.project)
    if a.imprint:
        from .stop import imprint_verify, imprint_write

        deviation = imprint_verify(machine.project)
        machine.project.journal.append("deviation", text=deviation or "no", assumed=True)
        imprint_write(machine.project)
        machine.project.state_write()
        machine.project.obstacles_write([])
        print(f"imprint set anew ({deviation or 'no deviation'})")
        return 0
    if not a.package:
        raise DirigentError("Which package? dirigent approve PROJECT PACKAGE")
    print(machine.approve(a.package, a.decision, missing=a.missing))
    return 0


def b_state(a) -> int:
    if a.state not in STATES_HUMAN - {"accepted"}:
        raise DirigentError("Only shipped and published can be set; accepted via dirigent approve")
    machine = _machine(a.project)
    ps = machine.package_state(a.package)
    order = ["accepted", "shipped", "published"]
    previously = order[order.index(a.state) - 1]
    if ps["state"] not in order[order.index(previously):]:
        raise DirigentError(f"{a.package} is {ps['state'] or 'open'}; {a.state} requires {previously}")
    machine.e("state", package=a.package, state=a.state, set_of="you")
    print(f"{a.package}: {a.state}")
    return 0


def b_scope(a) -> int:
    machine = _machine(a.project)
    scope = machine.state().get("scope")
    if a.packages and not a.add and not a.drop:
        if scope:
            raise DirigentError("scope is already fixed; changes with --add/--drop and --reason")
        known = {p.id for p in machine.packages()}
        absent = [p for p in a.packages if p not in known]
        if absent:
            raise DirigentError("not in the backlog: " + ", ".join(absent))
        machine.e("scope_set", release=a.release, target=a.target, packages=a.packages)
        print(f"scope fixed: {len(a.packages)} packages")
        return 0
    if not scope:
        raise DirigentError("Fix the scope first: dirigent scope PROJECT --release R --target '…' P-001 P-002")
    if not a.reason:
        raise DirigentError("Every change of the scope needs --reason")
    change = "added" if a.add else "dropped"
    if a.add and a.drop:
        change = "swapped"
    machine.e("scope_changed", change=change, add=a.add or [], drop=a.drop or [], reason=a.reason)
    print(f"scope {change}")
    return 0


def b_report(a) -> int:
    texts = []
    for project in _all_projects([a.project] if a.project else None):
        texts.append(report.daily_report(Machine(project), a.since))
    text = "\n".join(texts) or "No projects registered.\n"
    if a.file:
        text_write(Path(a.file), text)
        print(f"Report: {a.file}")
    else:
        print(text)
    return 0


def b_board(a) -> int:
    if a.serve:
        from .board_service import Service, server

        service = Service(a.projects or None, port=a.port)
        httpd = server(service)
        address = f"http://127.0.0.1:{service.port}/"
        print(f"Overview with buttons: {address}  (end with Ctrl+C)")
        if getattr(a, "open", False):
            import webbrowser

            webbrowser.open(address)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            httpd.server_close()
        return 0
    machines = [Machine(p) for p in _all_projects(a.projects)]
    for m in machines:
        m.observe()
    target = Path(a.file) if a.file else home() / "board.html"
    text_write(target, board.generate(machines))
    print(f"Overview: {target}")
    return 0


def b_metrics(a) -> int:
    machine = _machine(a.project)
    lines = report.metrics(machine.events(), machine.budget().unit)
    print("Stage        Tier       Size       Packages  Rounds/pkg  first time  Cost/accepted")
    for z in lines:
        first = "missing" if z["first_time"] is None else f"{z['first_time']:.0%}"
        cost = "missing" if z["cost_per_accepted"] is None else f"{z['cost_per_accepted']:.2f}"
        print(f"{z['stage']:<12} {z['tier']:<10} {z['size']:<10} {z['packages']:>6}  {z['rounds_per_package']:>12}  {first:>10}  {cost:>17}")
    print("\nProposals for the catalog (you decide):")
    for text in retro.catalog_proposals(machine):
        print(f"- {text}")
    return 0


def b_stop(a) -> int:
    projects = _all_projects(None if a.all_ else [a.project] if a.project else None)
    if not a.all_ and not a.project:
        raise DirigentError("dirigent stop PROJECT or dirigent stop --all")
    open_ = stop.stop(projects, a.all_, a.reason or "")
    for p in open_:
        print(f"NOT halted: {p['project']} process {p['pid']} in {p.get('workdir')}")
    print("Emergency stop set." + (" All executors halted." if not open_ else ""))
    return 0 if not open_ else 2


def b_resume(a) -> int:
    if not a.all_ and not a.project:
        raise DirigentError("dirigent resume PROJECT or dirigent resume --all")
    stop.lift(_all_projects(None if a.all_ else [a.project]), a.all_)
    print("Emergency stop lifted. Continue waiting packages with dirigent approve.")
    return 0


def b_cleanup(a) -> int:
    machine = _machine(a.project)
    listing = cleanup.listing(machine)
    for entry in listing:
        print(f"{entry['folder']}: {entry['reason']}")
    removable = [e["folder"] for e in listing if e["removable"]]
    if not removable:
        print("Nothing to remove.")
        return 0
    if not a.yes:
        answer = input(f"Remove {len(removable)} folders? [y/N] ").strip().lower() if sys.stdin.isatty() else ""
        if answer not in ("y", "yes", "j", "ja"):
            print("Nothing removed (confirm with --yes).")
            return 0
    for message in cleanup.remove(machine, removable):
        print(message)
    return 0


def b_comparison(a) -> int:
    if a.project:
        machine = _machine(a.project)
        flow, catalog = machine.flow, machine.catalog.path
    else:
        flow, catalog = Playbook.load(a.playbook), None
    sides = [comparison.Side.read("A", a.a), comparison.Side.read("B", a.b)]
    tasks, quantities = comparison.tasks_load(flow)
    print(f"Task set {quantities[:12]} ({len(tasks)} tasks). Rule: {comparison.RULE}")
    print("Estimate: " + comparison.projection(flow, tasks, sides, a.repetitions, None))
    if not a.yes:
        print("Nothing starts without --yes.")
        return 0
    result = comparison.compare(flow, sides, a.repetitions, catalog=catalog)
    print(comparison.table(result))
    print(f"\nResult stored: {result['store']}. Enter the path in the catalog entry under \"comparison\".")
    return 0


def b_contract(a) -> int:
    lines = contract_matrix.matrix(live=a.live, executor=a.executor, repetitions=a.repetitions)
    print(contract_matrix.text(lines))
    return 1 if any(z["result"] == "failed" for z in lines) else 0


def b_night(a) -> int:
    from . import schedule

    lines = schedule.night_run(a.projects or None, packages=a.packages)
    print(schedule.text(lines))
    return 0 if all(z["result"] not in ("error", "obstacle") for z in lines) else 2


def b_schedule(a) -> int:
    from . import schedule

    result = schedule.setup(a.time_of_day, remove=a.remove, execute=a.setup or a.remove)
    if a.setup:
        print(f"Entered, next run {schedule.next_run(a.time_of_day)} (UTC):\n{result}")
    elif a.remove:
        print(result)
    else:
        print(f"Would enter (with --setup):\n{result}")
    return 0


def b_mirror(a) -> int:
    machine = _machine(a.project)
    mirror = mirror_build(machine, a.owner, a.number, a.repo)
    if a.read_back:
        result = mirror.read_back()
        print(f"Read back: {result['result']}" + (f" ({result['reason']})" if result.get("reason") else ""))
        for package_id in result["approved"]:
            print(f"- {package_id} approved")
        for entry in result["refused"]:
            print(f"- {entry['package']} rejected: {entry['reason']}")
        if not a.execute:
            return 0
    if not a.execute:
        for s in mirror.plan():
            print(f"{s['package']}: issue {s['issue'] or 'new'}, state {s['state']}, slices {len(s['slices'])}")
        print("Plan only. Execute with --execute.")
        return 0
    result = mirror.execute()
    print(f"Mirror {result['result']}" + (f": {result.get('reason')}" if result.get("reason") else ""))
    for message in mirror.messages + result.get("error", []):
        print(f"- {message}")
    return 0


def b_retro(a) -> int:
    machine = _machine(a.project)
    print("Open improvements:")
    for line in retro.open_verify(machine) or ["no"]:
        print(f"- {line}")
    if a.target:
        scope = machine.state().get("scope") or {}
        machine.e("target_result", release=scope.get("release"), result=a.target)
        print(f"Release target: {a.target}")
    if a.new:
        if not a.metric or a.limit is None:
            raise DirigentError("A new improvement needs --metric and --limit")
        key_id = retro.new(machine, a.new, retro.feature_read(a.metric, a.comparison, a.limit))
        print(f"Neu: {key_id}")
    proposals = retro.context_proposals(machine)
    if proposals:
        print("New lesson proposals from context findings (confirm with dirigent lesson PROJECT --confirm ID):")
        for text in proposals:
            print(f"- {text}")
    from . import lessons

    old = [e for e in lessons.snapshot(machine.project).values() if e.get("status") in lessons.IN_ASSIGNMENT and lessons.expired(e)]
    if old:
        print("Expired lessons, no longer in assignments (dirigent lesson PROJECT --confirm ID or --discard ID):")
        for e in old:
            print(f"- {e['id']}: {e.get('applies', '')}")
    print("Proposals for the catalog:")
    for text in retro.catalog_proposals(machine):
        print(f"- {text}")
    return 0


def b_lesson(a) -> int:
    from . import lessons

    project = Project.load(a.project)
    if a.new:
        key = [w.strip().lower() for w in (a.keywords or "").split(",") if w.strip()] or None
        entry = lessons.new(project, a.new, occasion=a.occasion or "", evidence=a.evidence or "", keywords_listing=key,
                            detect=a.detect, expires=a.expires)
        print(f"Neu: {entry['id']}, applies until {entry['expires']}")
        if not a.detect:
            print("No detection rule; the keywords decide. Better: --detect path:src/** or --detect word:TEXT")
    for key_id in a.confirm or []:
        entry = lessons.status_set(project, key_id, "confirmed", detect=a.detect, expires=a.expires)
        print(f"{key_id}: confirmed, applies until {entry['expires']}")
    for key_id in a.discard or []:
        lessons.status_set(project, key_id, "discarded")
        print(f"{key_id}: discarded")
    if a.question:
        hits = lessons.selection(lessons.snapshot(project), a.question, a.count, files=a.question.split())
        print(lessons.assignment_text(hits) or "no matching confirmed lesson")
        return 0
    entries = lessons.snapshot(project)
    if not entries:
        print(f"No entries in {lessons.path(project)}")
    for e in entries.values():
        marks = [f"detect {', '.join(map(str, e['detect']))}"] if e.get("detect") else []
        if e.get("expires"):
            marks.append(f"expired since {e['expires']}" if lessons.expired(e) else f"until {e['expires']}")
        print(f"{e['id']} [{e.get('status')}] {e.get('applies', '')}" + (f" ({'; '.join(marks)})" if marks else ""))
    return 0


def b_journal_verify(a) -> int:
    from . import journal

    project = Project.load(a.project)
    events = project.journal.read()  # checks the hash chain, errors halt
    snapshot = journal.signatures_verify(events, journal.keys(create=False))
    print(f"Hash chain in order: {snapshot['count']} events.")
    if not snapshot["keys"]:
        print("No key in the home folder: signatures cannot be checked.")
        return 1
    if snapshot["without_signature"]:
        print(f"Without signature (written before DI-71): {len(snapshot['without_signature'])}, "
              f"no. {snapshot['without_signature'][0]} to {snapshot['without_signature'][-1]}.")
    if snapshot["wrong"]:
        print("Wrong signature, the journal was changed outside the Dirigent: no. "
              + ", ".join(str(n) for n in snapshot["wrong"]))
        return 1
    print("Signatures in order.")
    return 0


def b_analyze(a) -> int:
    from . import analysis

    result = analysis.analyze(_machine(a.project), a.package)
    if a.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(analysis.text(result), end="")
    return 0


def b_issues(a) -> int:
    from . import issues
    from .backlog import from_row, intake_gate
    from .frame import address_find

    m = _machine(a.project)
    snapshot = issues.fetch(m.project, a.repo, a.label)
    m.e("issues_read", repo=snapshot["repo"], label=snapshot["label"], count=len(snapshot["lines"]))
    print(f"{len(snapshot['lines'])} open issues with label {snapshot['label']} from {snapshot['repo']}")
    for line in snapshot["lines"]:
        defects = intake_gate(from_row(line), m.flow.intake)
        print(f"- {line['id']} {line['story']}: " + ("intake gate: " + "; ".join(defects) if defects else "ready to start"))
        places = address_find("\n".join([line["story"], *line["criteria"]]))
        if places:
            text = f"{line['id']}: text addresses a checker or the rules: " + "; ".join(f"“{p}”" for p in places)
            m.e("notice", text=text)
            print(f"  ! {text}")
    return 0


def b_replay(a) -> int:
    from . import replay

    report = replay.replay(_machine(a.project), a.package, Path(a.folder) if a.folder else None)
    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(replay.text(report), end="")
    return 0 if report["equal"] else 1


def b_diagram(a) -> int:
    from . import diagram
    from .playbook import Playbook

    flow = Playbook.load(a.playbook)
    if a.svg:
        Path(a.svg).write_text(diagram.svg(flow), encoding="utf-8")
        print(f"SVG written: {a.svg}")
    else:
        print(diagram.mermaid(flow), end="")
    return 0


def b_knowledge(a) -> int:
    from . import knowledge_graph

    g = knowledge_graph.build(_machine(a.project), with_words=a.words or a.format == "json")
    if a.format == "json":
        print(g.json())
    elif a.format == "mermaid":
        print(g.mermaid(without_words=not a.words))
    else:
        lines = knowledge_graph.summary(g)
        kinds: dict[str, int] = {}
        for k in g.nodes.values():
            kinds[k["kind"]] = kinds.get(k["kind"], 0) + 1
        print("Nodes: " + (", ".join(f"{n} {kind}" for kind, n in sorted(kinds.items())) or "none")
              + f"; edges: {len(g.edges)}")
        for z in lines:
            print(f"{z['lesson']} ({z['status']}): {z['applies']}")
            for title, keys in (("concerns", "files"), ("from finding", "findings"), ("used in", "used_in")):
                if z[keys]:
                    print(f"    {title}: {', '.join(z[keys])}")
        if not lines:
            print("No lessons yet; the graph then shows only packages, files and findings (--format json).")
    return 0


def b_options(a) -> int:
    machine = _machine(a.project)
    switches = machine.flow.switches
    settings = machine.settings
    print(f"Playbook {machine.flow.name} {machine.flow.version}")
    for line in switches.overview(machine.flow):
        chars = "on " if line["active"] else "off"
        roles = ", ".join(line["roles"]) or "–"
        off = f"; roles off: {', '.join(line['roles_off'])}" if line["roles_off"] else ""
        reason = f" ({line['reason']})" if line["reason"] else ""
        print(f"  [{chars}] {line['stage']:<20} {line['type']:<13} {roles}{off}{reason}")
    optional = [r for r, spec in machine.flow.roles.items() if spec.get("optional")]
    if optional:
        print("Roles to switch on: " + ", ".join(
            f"{r} ({'on' if switches.role_active(machine.flow, r) else 'off'})" for r in optional))
    print("Capabilities: " + ", ".join(f"{f} ({'on' if switches.capability(f) else 'off'})" for f in ("net",)))
    knowledge = (settings.get("knowledge") or {}).get("command")
    parts = {
        "Lessons in the assignment": "off" if (settings.get("lessons") or {}).get("off") else f"on, at most {(settings.get('lessons') or {}).get('count', 3)}",
        "Knowledge (knowledge.command)": " ".join(knowledge) if isinstance(knowledge, list) else (knowledge or "off"),
        "Handoff after the run": "off" if (settings.get("handoff") or {}).get("off") else "on",
        "Traceability in the evidence gate": "required" if (settings.get("traceability") or {}).get("required") else "off",
        "Mirror (GitHub project)": "on" if settings.get("mirror") else "off",
        "Notification": "off" if (settings.get("notification") or {}).get("off") else "on when set up",
        "Schedule": "off" if (settings.get("schedule") or {}).get("off") else "after dirigent schedule",
        "Open pull request": "on" if (settings.get("pull_request") or {}).get("open", True) else "off",
        "Guard": (settings.get("guard") or {}).get("mode", "signal"),
    }
    for name, value in parts.items():
        print(f"{name}: {value}")
    return 0


def b_roles_import(a) -> int:
    from . import roles_import

    messages = roles_import.import_(Path(a.plugin), verify=a.verify)
    for m in messages:
        print(f"{m.package}/{m.role}: {m.result} ({m.source})")
    divergent = [m for m in messages if m.result in ("divergent", "missing")]
    return 1 if a.verify and divergent else 0


def b_init(a) -> int:
    from . import init

    file, text = init.create(Path(a.path))
    print(f"{file}: {text}")
    print(f"Next: dirigent register NAME {Path(a.path).resolve()}, then dirigent options NAME")
    return 0


def b_trial(a) -> int:
    from . import trial

    return trial.execute(Path(a.folder) if a.folder else None)


def b_migrate(a) -> int:
    from . import migrate

    if a.playbook:
        changed = migrate.playbook_folder(Path(a.playbook))
        print("\n".join(changed) if changed else "Nothing to convert: the playbook already has the new format.")
        if not a.project:
            return 0
    if not a.project:
        raise DirigentError("Which project? dirigent migrate PROJECT or dirigent migrate --playbook FOLDER")
    machine = _machine(a.project)
    old = machine.state()["playbook"]
    machine.e("playbook_migration", playbook=machine.flow.name, version=machine.flow.version, previously=old)
    print(f"Switched from {old} to {machine.flow.name} {machine.flow.version}")
    return 0


def b_guard_trial(a) -> int:
    machine = _machine(a.project)
    hits: dict[str, int] = {}
    steps = 0
    for e in machine.events():
        if e["kind"] != "step_finished" or not e.get("commit"):
            continue
        steps += 1
        diff = gitops.git(machine.project.path, "show", "--format=", e["commit"], verify=False)
        if diff.returncode != 0:
            hits["unreadable"] = hits.get("unreadable", 0) + 1
            continue
        verdict = guard.verify("signal", [], e.get("paths") or [], diff.stdout)
        for category, count in verdict.categories.items():
            hits[category] = hits.get(category, 0) + count
    machine.e("guard_trial_run", steps=steps, hits=hits)
    print(f"Trial over {steps} steps: " + (", ".join(f"{k} {v}" for k, v in hits.items()) or "no hits"))
    print("Command logs are not stored; the trial checks diffs and paths.")
    print(guard.NOTICE)
    return 0


def b_net(a) -> int:
    from . import isolation, envelope

    data, _, error = envelope.load(a.project)
    if data is None:
        print("\n".join(error))
        return 1
    error = isolation.guard_setup(data["isolation"], list(data.get("net_targets") or []))
    if error:
        print("\n".join(error))
        return 1
    name = data["isolation"]["net_guard"]
    print(f"Net guard {name} runs in network {isolation.guard_net(name)}; let through: "
          + ", ".join(data["net_targets"]) + f". Rejections: {isolation.guard_log(name)}")
    return 0


def b_finding(a) -> int:
    machine = _machine(a.project)
    if a.key_id not in machine.package_state(a.package)["findings"]:
        raise DirigentError(f"finding {a.key_id} does not exist for {a.package}")
    machine.e("finding_status", package=a.package, key_id=a.key_id, status=a.status)
    print(f"{a.key_id}: {a.status}")
    return 0


# --- Parser ---------------------------------------------------------------------


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dirigent", description="Steers the flow from the idea to the review across several models and programs.")
    p.add_argument("--version", action="version", version=f"dirigent {__version__}")
    u = p.add_subparsers(dest="command", required=True)

    s = u.add_parser("register", help="register a project, set the budget")
    s.add_argument("name"); s.add_argument("path")
    s.add_argument("--budget-run", type=float); s.add_argument("--budget-month", type=float)
    s.add_argument("--unit", default="USD"); s.add_argument("--catalog")
    s.set_defaults(f=b_register)

    s = u.add_parser("status", help="all projects: next package, open holds")
    s.add_argument("projects", nargs="*"); s.set_defaults(f=b_status)

    s = u.add_parser("idea", help="create an idea file and open the exploration")
    s.add_argument("project"); s.add_argument("text"); s.add_argument("--open", dest="open_", metavar="PROGRAM")
    s.set_defaults(f=b_idea)

    s = u.add_parser("ready", help="preflight check for the project")
    s.add_argument("project"); s.add_argument("package", nargs="?"); s.add_argument("--without-check-command", action="store_true")
    s.set_defaults(f=b_ready)

    s = u.add_parser("plan", help="stages, roles, tiers, models, costs; starts nothing")
    s.add_argument("project"); s.add_argument("package"); s.add_argument("--role", action="append")
    s.set_defaults(f=b_plan)

    s = u.add_parser("run", help="run up to the next hold")
    s.add_argument("project"); s.add_argument("package", nargs="?"); s.add_argument("--role", action="append")
    s.add_argument("--unattended", action="store_true"); s.add_argument("--without-preflight", action="store_true")
    s.set_defaults(f=b_run)

    s = u.add_parser("wave", help="run several packages ready to start with separate areas at the same time")
    s.add_argument("project"); s.add_argument("--packages", type=int, default=3)
    s.add_argument("--unattended", action="store_true"); s.add_argument("--without-preflight", action="store_true")
    s.set_defaults(f=b_wave)

    s = u.add_parser("remind", help="send due reminders about waiting holds")
    s.add_argument("projects", nargs="*")
    s.set_defaults(f=b_remind)

    s = u.add_parser("approve", help="confirm a hold")
    s.add_argument("project"); s.add_argument("package", nargs="?"); s.add_argument("--decision")
    s.add_argument("--imprint", action="store_true", help="accept a checked deviation of the imprint")
    s.add_argument("--missing", help="with --decision partial: what is not delivered and why (one point per line)")
    s.set_defaults(f=b_approve)

    s = u.add_parser("state", help="set shipped or published")
    s.add_argument("project"); s.add_argument("package"); s.add_argument("state"); s.set_defaults(f=b_state)

    s = u.add_parser("scope", help="fix or change the release target and scope")
    s.add_argument("project"); s.add_argument("packages", nargs="*"); s.add_argument("--release"); s.add_argument("--target")
    s.add_argument("--add", nargs="+"); s.add_argument("--drop", nargs="+"); s.add_argument("--reason")
    s.set_defaults(f=b_scope)

    s = u.add_parser("report", help="daily report from the journal")
    s.add_argument("project", nargs="?"); s.add_argument("--since"); s.add_argument("--file"); s.set_defaults(f=b_report)

    s = u.add_parser("board", help="overview as one HTML file")
    s.add_argument("projects", nargs="*"); s.add_argument("--file")
    s.add_argument("--serve", action="store_true", help="start a local page with buttons on 127.0.0.1")
    s.add_argument("--port", type=int, default=8765); s.set_defaults(f=b_board)

    s = u.add_parser("overview", help="open the overview page with buttons and settings in the browser")
    s.add_argument("projects", nargs="*"); s.add_argument("--port", type=int, default=8765)
    s.add_argument("--not-open", dest="open", action="store_false", help="do not open the browser")
    s.set_defaults(f=b_board, serve=True, file=None, open_=True)

    s = u.add_parser("metrics", help="per stage, tier and size; proposals for the catalog")
    s.add_argument("project"); s.set_defaults(f=b_metrics)

    s = u.add_parser("stop", help="emergency stop: halt executors")
    s.add_argument("project", nargs="?"); s.add_argument("--all", dest="all_", action="store_true"); s.add_argument("--reason")
    s.set_defaults(f=b_stop)

    s = u.add_parser("resume", help="lift the emergency stop (only by you)")
    s.add_argument("project", nargs="?"); s.add_argument("--all", dest="all_", action="store_true"); s.set_defaults(f=b_resume)

    s = u.add_parser("cleanup", help="clean up working folders")
    s.add_argument("project"); s.add_argument("--yes", action="store_true"); s.set_defaults(f=b_cleanup)

    s = u.add_parser("comparison", help="comparison run of two settings")
    s.add_argument("project", nargs="?"); s.add_argument("--playbook", default="software")
    s.add_argument("--a", required=True, help="executor=…,model=…[,acceptance_model=…]")
    s.add_argument("--b", required=True); s.add_argument("--repetitions", type=int, default=1)
    s.add_argument("--yes", action="store_true"); s.set_defaults(f=b_comparison)

    s = u.add_parser("contract", help="contract tests of the executors as a matrix")
    s.add_argument("--live", action="store_true"); s.add_argument("--executor", action="append")
    s.add_argument("--repetitions", type=int, default=1); s.set_defaults(f=b_contract)

    s = u.add_parser("night", help="unattended run of all projects for the scheduler, with daily report")
    s.add_argument("projects", nargs="*"); s.add_argument("--packages", type=int, help="at most this many packages per project")
    s.set_defaults(f=b_night)

    s = u.add_parser("schedule", help="enter the nightly run in cron or the Windows Task Scheduler")
    s.add_argument("--time", dest="time_of_day", default="02:00", help="HH:MM in the time of the machine")
    s.add_argument("--setup", action="store_true"); s.add_argument("--remove", action="store_true")
    s.set_defaults(f=b_schedule)

    s = u.add_parser("mirror", help="mirror the state into a GitHub project")
    s.add_argument("project"); s.add_argument("--owner"); s.add_argument("--number", type=int)
    s.add_argument("--repo", help="owner/name"); s.add_argument("--execute", action="store_true")
    s.add_argument("--read-back", action="store_true", help="take over approvals by click in the field Approval")
    s.set_defaults(f=b_mirror)

    s = u.add_parser("retro", help="retrospective: check and fix improvements")
    s.add_argument("project"); s.add_argument("--new"); s.add_argument("--metric"); s.add_argument("--comparison", default="<=")
    s.add_argument("--limit", type=float); s.add_argument("--target", choices=["reached", "partial", "not"])
    s.set_defaults(f=b_retro)

    s = u.add_parser("lesson", help="show, create, confirm or discard lessons of the project (DI-50)")
    s.add_argument("project"); s.add_argument("--new", help="what applies from now on"); s.add_argument("--occasion")
    s.add_argument("--evidence"); s.add_argument("--keywords", help="separated by commas")
    s.add_argument("--confirm", action="append"); s.add_argument("--discard", action="append")
    s.add_argument("--detect", action="append", metavar="RULE",
                   help="rule by which the code recognizes that the lesson applies: path:PATTERN or word:TEXT (DI-85)")
    s.add_argument("--expires", metavar="YYYY-MM-DD", help="last day the lesson applies (default: lessons.valid_days, 180)")
    s.add_argument("--question", help="show the best-matching confirmed lessons for a text")
    s.add_argument("--count", type=int, default=3)
    s.set_defaults(f=b_lesson)

    s = u.add_parser("knowledge", help="show the knowledge graph from journal and lessons (DI-61)")
    s.add_argument("project")
    s.add_argument("--format", choices=("listing", "json", "mermaid"), default="listing")
    s.add_argument("--words", action="store_true", help="take keywords along as nodes")
    s.set_defaults(f=b_knowledge)

    s = u.add_parser("journal-verify", help="check hash chain and signatures of the journal (DI-71)")
    s.add_argument("project"); s.set_defaults(f=b_journal_verify)

    s = u.add_parser("analyze", help="timeline of a package from the journal: duration, costs, ways back (DI-69)")
    s.add_argument("project")
    s.add_argument("package")
    s.add_argument("--json", action="store_true")
    s.set_defaults(f=b_analyze)

    s = u.add_parser("issues", help="take over open GitHub issues with a label as packages (DI-72)")
    s.add_argument("project")
    s.add_argument("--repo", help="owner/name; else issues.repo or mirror.repo")
    s.add_argument("--label", help="default dirigent")
    s.set_defaults(f=b_issues)

    s = u.add_parser("replay", help="replay a run of a package from the journal against the mock (DI-77)")
    s.add_argument("project")
    s.add_argument("package")
    s.add_argument("--folder", help="working folder for copy and journal; default a temp folder")
    s.add_argument("--json", action="store_true")
    s.set_defaults(f=b_replay)

    s = u.add_parser("diagram", help="process image of a playbook as Mermaid or SVG (DI-68)")
    s.add_argument("playbook", nargs="?", default="software", help="name or folder, default software")
    s.add_argument("--svg", help="write SVG to this file instead of printing Mermaid")
    s.set_defaults(f=b_diagram)

    s = u.add_parser("roles-import", help="generate the perspective of the roles from a plugin checkout (DI-53)")
    s.add_argument("plugin", help="folder of a plugin checkout with agents/")
    s.add_argument("--verify", action="store_true", help="only report where the source differs; return code 1 on a difference")
    s.set_defaults(f=b_roles_import)

    s = u.add_parser("init", help="create a commented .claude/workflow.json or add the section dirigent (DI-59)")
    s.add_argument("path", nargs="?", default="."); s.set_defaults(f=b_init)

    s = u.add_parser("trial", help="trial without a key: sample project against the mock (DI-58)")
    s.add_argument("--folder", help="new folder for sample project and Dirigent; else a temporary one")
    s.set_defaults(f=b_trial)

    s = u.add_parser("options", help="show which stages, roles and extras are on in the project (DI-49)")
    s.add_argument("project"); s.set_defaults(f=b_options)

    s = u.add_parser("migrate", help="switch the project to the present version of the playbook; "
                     "old file and folder names are moved automatically (DI-79)")
    s.add_argument("project", nargs="?")
    s.add_argument("--playbook", help="convert a playbook folder of your own from the old format (paket.json)")
    s.set_defaults(f=b_migrate)

    s = u.add_parser("guard-trial", help="trial of the guard rules over logged steps")
    s.add_argument("project"); s.set_defaults(f=b_guard_trial)

    s = u.add_parser("net", help="set up the net guard: only the net_targets of the envelope reachable (DI-41)")
    s.add_argument("project")
    s.set_defaults(f=b_net)
    s = u.add_parser("finding", help="set the status of a finding")
    s.add_argument("project"); s.add_argument("package"); s.add_argument("key_id")
    s.add_argument("status", choices=["fixed", "rejected", "open"]); s.set_defaults(f=b_finding)
    return p


# Commands and options from before the English rename keep working (DI-79).
OLD_COMMANDS = {
    "anmelden": "register", "idee": "idea", "bereit": "ready", "lauf": "run", "welle": "wave",
    "erinnern": "remind", "freigeben": "approve", "zustand": "state", "umfang": "scope",
    "bericht": "report", "uebersicht": "overview", "kennzahlen": "metrics", "stopp": "stop",
    "weiter": "resume", "aufraeumen": "cleanup", "vergleich": "comparison", "vertrag": "contract",
    "nacht": "night", "zeitplan": "schedule", "spiegel": "mirror", "lektion": "lesson",
    "wissen": "knowledge", "protokoll-pruefen": "journal-verify", "auswerten": "analyze",
    "nachspielen": "replay", "bild": "diagram", "rollen-import": "roles-import", "probe": "trial",
    "optionen": "options", "umstellen": "migrate", "waechter-probe": "guard-trial", "netz": "net",
    "befund": "finding",
}
OLD_OPTIONS = {
    "--abdruck": "--imprint", "--ablaufpaket": "--playbook", "--alle": "--all", "--anlass": "--occasion",
    "--anzahl": "--count", "--ausfuehren": "--execute", "--ausfuehrer": "--executor", "--beleg": "--evidence",
    "--besitzer": "--owner", "--bestaetigen": "--confirm", "--budget-lauf": "--budget-run",
    "--budget-monat": "--budget-month", "--datei": "--file", "--dienen": "--serve", "--einheit": "--unit",
    "--einrichten": "--setup", "--entfernen": "--remove", "--entscheidung": "--decision", "--fehlt": "--missing",
    "--frage": "--question", "--grenze": "--limit", "--grund": "--reason", "--hinzu": "--add", "--ja": "--yes",
    "--katalog": "--catalog", "--kennzahl": "--metric", "--neu": "--new", "--nicht-oeffnen": "--not-open",
    "--nummer": "--number", "--oeffnen": "--open", "--ohne-pruefbefehl": "--without-check-command",
    "--ohne-vorab": "--without-preflight", "--ordner": "--folder", "--pakete": "--packages",
    "--pruefen": "--verify", "--rolle": "--role", "--schlagwoerter": "--keywords", "--seit": "--since",
    "--uhrzeit": "--time", "--unbeaufsichtigt": "--unattended", "--vergleich": "--comparison",
    "--verwerfen": "--discard", "--weg": "--drop", "--wiederholungen": "--repetitions", "--woerter": "--words",
    "--ziel": "--target", "--zuruecklesen": "--read-back",
}


def _old_names(argv: list[str]) -> list[str]:
    """Translates old command and option names; values stay as they are, except old choices."""
    result = []
    command_seen = False
    for value in argv:
        if not command_seen and not value.startswith("-"):
            command_seen = True
            value = OLD_COMMANDS.get(value, value)
        elif value.startswith("--"):
            option, equals, rest = value.partition("=")
            value = OLD_OPTIONS.get(option, option) + equals + rest
        result.append(value)
    return result


def main(argv: list[str] | None = None) -> int:
    argv = _old_names(list(sys.argv[1:] if argv is None else argv))
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (OSError, ValueError):
            pass
    p = parser()
    # Before Python 3.12 argparse no longer takes positional arguments with nargs="*"
    # when options stand before them; they end up here.
    arguments, rest = p.parse_known_args(argv)
    if rest:
        if isinstance(getattr(arguments, "packages", None), list) and not any(r.startswith("-") for r in rest):
            arguments.packages.extend(rest)
        else:
            p.error("unknown arguments: " + " ".join(rest))
    try:
        return int(arguments.f(arguments) or 0)
    except DirigentError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
