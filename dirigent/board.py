"""Overview as one HTML file (DI-01, DI-02).

As a file without buttons; with ``dirigent board --serve`` as a local page with
buttons for approve, stop and resume (see ``board_service``).

Exactly three blocks: What is next? What is being worked on right now? Is
the state on plan? Every value belongs to one of the three blocks. Missing values
show as “missing”, never as 0. Packages that need you are at the top.
"""

from __future__ import annotations

import html
from typing import TYPE_CHECKING

from .budget import Budget
from .common import time_text
from .state import age_text, display, wait_text

if TYPE_CHECKING:
    from .machine import Machine

MISSING = '<span class="missing">missing</span>'

STYLE = """
:root { --bg:#fafafa; --text:#1b1b1b; --edge:#d8d8d8; --muted:#666; --warn:#a24b00; --good:#1d6b35; --card:#fff; }
@media (prefers-color-scheme: dark) { :root { --bg:#151515; --text:#eaeaea; --edge:#333; --muted:#9a9a9a; --warn:#ffb067; --good:#7fd49a; --card:#1e1e1e; } }
body { font: 15px/1.5 system-ui, sans-serif; background: var(--bg); color: var(--text); margin: 0; padding: 16px; }
main { max-width: 1100px; margin: 0 auto; display: grid; gap: 16px; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); }
section { background: var(--card); border: 1px solid var(--edge); border-radius: 8px; padding: 12px 16px; }
h1 { max-width: 1100px; margin: 0 auto 12px; font-size: 20px; }
h2 { font-size: 16px; margin: 4px 0 8px; }
ul { padding-left: 18px; margin: 4px 0; }
.waits { color: var(--warn); font-weight: 600; }
.missing { color: var(--warn); font-style: italic; }
.muted { color: var(--muted); font-size: 13px; }
.button { display: inline-block; margin: 4px 6px 0 0; }
button { font: inherit; padding: 2px 10px; border-radius: 6px; border: 1px solid var(--edge); background: var(--card); color: var(--text); cursor: pointer; }
button.danger { border-color: var(--warn); color: var(--warn); }
.message { max-width: 1100px; margin: 0 auto 12px; padding: 8px 12px; border: 1px solid var(--edge); border-radius: 6px; background: var(--card); }
.bar { max-width: 1100px; margin: 0 auto 12px; }
table { border-collapse: collapse; width: 100%; } td, th { text-align: left; padding: 2px 6px; border-bottom: 1px solid var(--edge); }
"""


def _e(text: object) -> str:
    return html.escape(str(text))


def _shape(token: str, action: str, fields: dict[str, str], label: str, selection: list[str] | None = None,
          class_: str = "") -> str:
    hidden = "".join(f'<input type="hidden" name="{_e(k)}" value="{_e(v)}">' for k, v in fields.items())
    choice = ""
    if selection:
        choice = '<select name="decision">' + "".join(f'<option>{_e(w)}</option>' for w in selection) + "</select> "
    return (f'<form method="post" action="/{_e(action)}" class="button"><input type="hidden" name="token" value="{_e(token)}">'
            f'{hidden}{choice}<button class="{_e(class_)}">{_e(label)}</button></form>')


DECISIONS = {"three_rounds": ["next", "shorten", "criterion"]}
WITHOUT_BUTTON = {"stop"}  # the emergency stop is lifted with “Resume” on the project, then approve


def generate(machines: list["Machine"], token: str | None = None, message: str | None = None) -> str:
    parts = ["<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">",
             "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">",
             f"<title>Dirigent overview</title><style>{STYLE}</style></head><body>",
             f"<h1>Dirigent · overview <span class=\"muted\">generated {time_text()}</span></h1>"]
    if message:
        parts.append(f'<p class="message">{_e(message)}</p>')
    if token:
        parts.append('<div class="bar">' + _shape(token, "stop", {"project": ""}, "Stop all", class_="danger")
                     + _shape(token, "resume", {"project": ""}, "Lift the emergency stop for all")
                     + ' <a href="/setup">Register a project</a></div>')
    if token and not machines:
        parts.append('<p class="message">No project registered yet. <a href="/setup">Register a project</a></p>')
    for machine in machines:
        parts.append(_project(machine, token))
    parts.append("</body></html>")
    return "\n".join(parts)


def _project(machine: "Machine", token: str | None = None) -> str:
    state = machine.state()
    events = machine.events()
    types = machine.flow.stage_types
    packages = state["packages"]
    b = Budget(machine.project.budget, events)

    # Block 1: What is next?
    next_ = []
    waiting = sorted(((pid, p) for pid, p in packages.items() if p["waits"]), key=lambda x: x[1]["waits"]["since"])
    for pid, p in waiting:
        button = ""
        if token and p["waits"]["reason"] not in WITHOUT_BUTTON:
            button = _shape(token, "approve", {"project": machine.project.name, "package": pid}, "Approve",
                          DECISIONS.get(p["waits"]["reason"]))
        next_.append(f'<li class="waits">{_e(pid)}: {_e(wait_text(p))}<br><span class="muted">needs: '
                         f'{_e(p["waits"].get("needs")) if p["waits"].get("needs") else MISSING}</span>{button}</li>')
    for pid, p in packages.items():
        if p["blocked"] and not p["waits"]:
            next_.append(f'<li class="waits">{_e(pid)}: {_e(wait_text(p))}</li>')
    try:
        candidate = machine.pull()
        next_.append(f"<li>next package: {_e(candidate.id + ' – ' + candidate.story) if candidate else 'none ready to start'}</li>")
    except Exception as error:  # noqa: BLE001
        next_.append(f"<li class=\"missing\">backlog not readable: {_e(error)}</li>")
    if state["stop"]:
        next_.insert(0, f'<li class="waits">emergency stop active since {_e(state["stop"]["since"])}</li>')

    # Block 2: What is being worked on?
    work = []
    for pid, p in packages.items():
        if p["waits"] or p["blocked"] or p["finished"]:
            continue
        if p["open_steps"] or p["stage"]:
            work.append(f"<tr><td>{_e(pid)}</td><td>{_e(display(p, types))}</td><td>{_e(p['stage'] or '')}</td>"
                          f"<td>{_e(age_text(p['last_change']))}</td></tr>")
    snapshot = {}
    for pid, p in packages.items():
        snapshot[display(p, types)] = snapshot.get(display(p, types), 0) + 1

    # Block 3: Is the state on plan?
    plan = []
    scope = state.get("scope")
    if scope:
        plan.append(f"<li>Scope: baseline {len(scope['baseline'])}, now {len(scope['current'])}, "
                    f"{len(scope['changes'])} change(s)</li>")
        plan.append(f"<li>Release target: {_e(scope['target']) if scope.get('target') else MISSING}</li>")
    else:
        plan.append(f"<li>Scope against baseline: {MISSING} (scope not fixed)</li>")
    ran = [p for p in packages.values() if p["runs"]]
    if ran:
        plan.append(f"<li>Rework: {sum(p['rounds_total'] for p in ran)} rounds in {len(ran)} packages</li>")
    else:
        plan.append(f"<li>Rework: {MISSING} (no run yet)</li>")
    total = b.snapshot()
    cost = f"{total.total:.2f} {b.unit}" if total.steps else MISSING
    if total.unknown:
        cost += f' <span class="missing">({total.unknown} steps without costs)</span>'
    plan.append(f"<li>Costs overall: {cost}</li>")
    plan.append(f"<li>Budget per run: {f'{b.run_amount:.2f} {b.unit}' if b.run_amount else MISSING}</li>")
    for run, tiers in list(state["budget_messages"].items())[-5:]:
        plan.append(f"<li class=\"waits\">Run {_e(run)}: {', '.join(f'{s} %' for s in tiers)} of the budget</li>")
    open_ = sum(1 for p in packages.values() for finding in p["findings"].values() if finding["status"] == "open")
    plan.append(f"<li>open findings: {open_}</li>")
    plan.append("<li>States: " + (", ".join(f"{_e(k)} {v}" for k, v in sorted(snapshot.items())) or MISSING) + "</li>")

    buttons = ""
    if token:
        name = machine.project.name
        buttons = (_shape(token, "resume", {"project": name}, "Resume (lift the emergency stop)") if state["stop"]
                   else _shape(token, "stop", {"project": name}, "Stop", class_="danger"))
        buttons += f' <a class="muted" href="/project?name={_e(name)}">Control and settings →</a>'
    return (
        f"<h1>{_e(machine.project.name)} {buttons}</h1><main>"
        f"<section><h2>What is next?</h2><ul>{''.join(next_)}</ul></section>"
        f"<section><h2>What is being worked on right now?</h2>"
        + (f"<table><tr><th>Package</th><th>State</th><th>Stage</th><th>Age</th></tr>{''.join(work)}</table>" if work else "<p>nothing in progress</p>")
        + "</section>"
        f"<section><h2>Is the state on plan?</h2><ul>{''.join(plan)}</ul></section></main>"
    )
