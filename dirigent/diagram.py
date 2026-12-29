"""Process image of a playbook as Mermaid and as a plain SVG (DI-68).

The image comes only from ``package.json``: stages in their order, shape by type,
roles (optional ones with ○) and the ways back of the gates as dashed edges. Stages whose
roles run at the same time appear as lanes side by side: every role is a
step of its own with its own executor and its own model.
"""

from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Any

from .playbook import STANDARD_FOLDER, Playbook, Stage
from .common import json_read
from .catalog import STANDARD_CATALOG

SHAPES = {
    "execution": ('["', '"]'),
    "verdict": ('{{"', '"}}'),
    "gate": ('{"', '"}'),
    "human": ('(["', '"])'),
    "external_effect": ('[["', '"]]'),
}
OTHER_SHAPE = ('[/"', '"/]')
TARGETS_OUTSIDE = {"backlog": "Backlog", "halt": "You"}
COLORS = {
    "execution": "#dbeafe", "verdict": "#fef3c7", "gate": "#fee2e2", "human": "#dcfce7",
    "external_effect": "#ede9fe",
}


def _roles(flow: Playbook, stage: Stage, at_most: int = 4) -> list[str]:
    names = [("○ " if (flow.roles.get(r) or {}).get("optional") else "") + r for r in stage.roles]
    if len(names) > at_most:
        names = names[:at_most] + [f"+{len(names) - at_most}"]
    return names


def _optional(flow: Playbook, stage: Stage) -> bool:
    return bool(stage.roles) and all((flow.roles.get(r) or {}).get("optional") for r in stage.roles)


def ways_back(flow: Playbook) -> list[tuple[str, str, str]]:
    """(from stage, to stage or backlog/you, verdict) for every way back that is not ``next``."""
    edges = []
    for stage in flow.stages:
        gate = flow.gates.get(stage.gate or "") if stage.type_ in ("verdict", "gate") else None
        for verdict, target in ((gate or {}).get("way_back") or {}).items():
            if target != "next":
                edges.append((stage.name, TARGETS_OUTSIDE.get(target, target), verdict))
        if isinstance(stage.raw.get("way_back"), str):
            edges.append((stage.name, TARGETS_OUTSIDE.get(stage.raw["way_back"], stage.raw["way_back"]), "red"))
    return edges


def _id(name: str, names: list[str]) -> str:
    return f"s{names.index(name)}" if name in names else name.lower()


def _mm(text: str) -> str:
    return text.replace('"', "#quot;")


def parallel(stage: Stage) -> bool:
    """Do several roles (or a swarm) of this stage run at the same time?"""
    return bool(stage.raw.get("parallel")) and (len(stage.roles) > 1 or stage.type_ == "swarm")


def model_hint(stage: Stage) -> str:
    if stage.raw.get("other_family_as"):
        return f"other model family than {stage.raw['other_family_as']}" + (
            f", only {stage.raw['only_tier']}" if stage.raw.get("only_tier") else "")
    if stage.raw.get("other_model_as"):
        return f"other model than {stage.raw['other_model_as']}"
    if stage.type_ == "swarm" and parallel(stage):
        return "many instances at the same time"
    if parallel(stage):
        return "at the same time, each role its own step with its own model choice"
    return ""


def _role_text(flow: Playbook, role: str) -> str:
    return ("○ " if (flow.roles.get(role) or {}).get("optional") else "") + role


def mermaid(flow: Playbook) -> str:
    names = [s.name for s in flow.stages]
    lines = ["flowchart TD"]
    optional: list[str] = []
    for i, stage in enumerate(flow.stages):
        notice = model_hint(stage)
        if parallel(stage) and stage.type_ != "swarm":
            lines.append(f'  subgraph s{i}["{_mm(stage.name + " · " + notice)}"]')
            lines.append("    direction LR")
            for j, role in enumerate(stage.roles):
                lines.append(f'    s{i}r{j}["{_mm(_role_text(flow, role))}"]')
                if (flow.roles.get(role) or {}).get("optional"):
                    optional.append(f"s{i}r{j}")
            lines.append("  end")
            continue
        on, to = SHAPES.get(stage.type_, OTHER_SHAPE)
        roles = _roles(flow, stage)
        if stage.type_ == "swarm" and parallel(stage):
            roles = [f"{r} ×N" for r in roles]
        text = f"<b>{stage.name}</b>" + (f"<br/><small>{', '.join(roles)}</small>" if roles else "")
        if notice:
            text += f"<br/><small><i>{notice}</i></small>"
        lines.append(f"  s{i}{on}{_mm(text)}{to}")
        if _optional(flow, stage):
            optional.append(f"s{i}")
    for i in range(len(names) - 1):
        lines.append(f"  s{i} --> s{i + 1}")
    outside = set()
    for of, after, verdict in ways_back(flow):
        if after in TARGETS_OUTSIDE.values():
            outside.add(after)
        lines.append(f'  {_id(of, names)} -. "{_mm(verdict)}" .-> {_id(after, names)}')
    for name in sorted(outside):
        lines.append(f"  {name.lower()}([{name}])")
    lines.append("  classDef optional stroke-dasharray: 5 5")
    if optional:
        lines.append(f"  class {','.join(optional)} optional")
    return "\n".join(lines) + "\n"


# --- SVG in the style of the process image from the Workflow Plugin -------------------------

WIDTH = 1200
MARGIN = 32
COLUMNS = 4
GAP = 26
MONO_CHARS = 0.61
SANS_CHARS = 0.54

TYPES = {
    "execution": ("work", "Execution: roles write code, tests or docs in their write area."),
    "verdict": ("verdict", "Verdict: roles check and judge; the code reads out the verdict."),
    "gate": ("gate", "Gate in code: decides without a model, such as check command green."),
    "human": ("human", "You: hold at which the Dirigent waits for you."),
    "external_effect": ("outside", "External effect: code acts outward, such as a pull request as draft."),
    "script": ("gate", ""),
    "tool": ("gate", ""),
}

STYLE = """
  :root, svg {
    --bg: #ffffff; --text: #1f2328; --muted: #59636e; --line: #d1d9e0;
    --card: #f6f8fa; --chip: #ffffff; --chip-edge: #d1d9e0;
    --work: #1f6feb; --work-light: #ddf4ff;
    --verdict: #8250df; --verdict-light: #fbefff;
    --gate: #cf222e; --gate-light: #ffebe9;
    --human: #1a7f37; --human-light: #dafbe1;
    --outside: #bc4c00; --outside-light: #fff1e5;
    --other: #0f8a7e; --other-light: #dcf7f2;
    --dirigent: #24292f; --dirigent-light: #eaeef2;
  }
  @media (prefers-color-scheme: dark) {
    :root, svg {
      --bg: #0d1117; --text: #e6edf3; --muted: #9198a1; --line: #3d444d;
      --card: #151b23; --chip: #0d1117; --chip-edge: #3d444d;
      --work: #4493f8; --work-light: #0c2d6b;
      --verdict: #ab7df8; --verdict-light: #2c1a4d;
      --gate: #ff7b72; --gate-light: #490202;
      --human: #3fb950; --human-light: #04260f;
      --outside: #f0883e; --outside-light: #3d2410;
      --other: #3ec4b1; --other-light: #0b3530;
      --dirigent: #d1d9e0; --dirigent-light: #212830;
    }
  }
  text { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans", Helvetica, Arial, sans-serif; fill: var(--text); }
  .mono { font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, "DejaVu Sans Mono", monospace; }
  .muted { fill: var(--muted); }
  .title { font-size: 30px; font-weight: 700; }
  .subtitle { font-size: 15px; fill: var(--muted); }
  .h3 { font-size: 14px; font-weight: 700; }
  .small { font-size: 12px; }
  .mini { font-size: 11px; }
  .bg { fill: var(--bg); }
  .card { fill: var(--card); stroke: var(--line); }
  .chip { fill: var(--chip); stroke: var(--chip-edge); }
  .chip-optional { fill: var(--chip); stroke: var(--chip-edge); stroke-dasharray: 4 3; }
  .arrow { stroke: var(--muted); stroke-width: 1.6; fill: none; }
"""


def _mono_width(text: str, size: float = 11) -> float:
    return len(text) * size * MONO_CHARS


def _wrap(text: str, width: float, size: float) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if current and len(trial) * size * SANS_CHARS > width:
            lines.append(current)
            current = word
        else:
            current = trial
    if current:
        lines.append(current)
    return lines


class _Diagram:
    def __init__(self) -> None:
        self.parts: list[str] = []

    def text(self, x: float, y: float, content: str, class_: str = "", style: str = "") -> None:
        k = f' class="{class_}"' if class_ else ""
        s = f' style="{style}"' if style else ""
        self.parts.append(f'<text x="{x:.1f}" y="{y:.1f}"{k}{s}>{escape(content)}</text>')

    def rect(self, x: float, y: float, b: float, h: float, r: float = 10, class_: str = "",
                 style: str = "") -> None:
        k = f' class="{class_}"' if class_ else ""
        s = f' style="{style}"' if style else ""
        self.parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{b:.1f}" height="{h:.1f}" rx="{r}"{k}{s}/>')

    def arrow(self, points: list[tuple[float, float]]) -> None:
        d = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in points)
        self.parts.append(f'<path d="{d}" class="arrow" marker-end="url(#tip)"/>')

    def chip(self, x: float, y: float, name: str, optional: bool = False, width: float | None = None) -> float:
        b = width if width is not None else _mono_width(name) + 14
        size = 11.0
        while size > 8 and _mono_width(name, size) > b - 12:
            size -= 0.5
        self.rect(x, y, b, 20, 6, "chip-optional" if optional else "chip")
        self.text(x + 6, y + 14, name, "mono", f"font-size:{size}px")
        return b

    def mark(self, x: float, y: float, content: str, color: str) -> float:
        b = _mono_width(content, 10.5) + 14
        self.rect(x, y, b, 18, 9, style=f"fill: var(--{color}-light); stroke: var(--{color})")
        self.text(x + 7, y + 13, content, "mono", f"font-size:10.5px; fill: var(--{color}); font-weight:600")
        return b


def _card_content(flow: Playbook, stage: Stage, edges: list[tuple[str, str, str]],
                  width: float) -> list[tuple[str, Any]]:
    """Building blocks of a card from top to bottom: (kind, value)."""
    parts: list[tuple[str, Any]] = []
    marks = []
    if parallel(stage):
        marks.append(("‖ at the same time" if stage.type_ != "swarm" else "‖ many at the same time", "other"))
    if stage.raw.get("other_family_as"):
        marks.append((f"≠ family {stage.raw['other_family_as']}", "other"))
    elif stage.raw.get("other_model_as"):
        marks.append((f"≠ model {stage.raw['other_model_as']}", "other"))
    if stage.raw.get("only_tier"):
        marks.append((f"only {stage.raw['only_tier']}", "other"))
    tier = None if stage.raw.get("only_tier") else _tier(stage)
    if tier:
        marks.append((f"model: {tier}", "dirigent"))
    if stage.raw.get("planning_from"):
        marks.append((f"ab {stage.raw['planning_from']}", "work"))
    if stage.raw.get("blind"):
        marks.append(("blind", "work"))
    if stage.raw.get("user_path"):
        marks.append(("user path", "verdict"))
    row: list[tuple[str, str]] = []
    for mark in marks:
        if row and sum(_mono_width(m, 10.5) + 20 for m, _ in row + [mark]) > width - 24:
            parts.append(("marks", row))
            row = []
        row.append(mark)
    if row:
        parts.append(("marks", row))
    if parallel(stage) and stage.type_ != "swarm":
        parts.append(("paragraph", "All roles run side by side, each as a step of its own with its own model."))
    if stage.type_ == "swarm":
        parts += [("chip", (f"{r} ×N", False)) for r in stage.roles]
    else:
        chips = []
        for role in stage.roles:
            spec = flow.roles.get(role) or {}
            name = role + (" 🌐" if "net" in (spec.get("capabilities") or []) else "")
            chips.append((("○ " if spec.get("optional") else "") + name, bool(spec.get("optional"))))
        if parallel(stage):
            parts += [("lanes", chips[i:i + 2]) for i in range(0, len(chips), 2)]
        else:
            parts += [("chip", c) for c in chips]
    notice = {"gate": "check command, traceability, red before green, extra checks",
               "external_effect": "draft; CI state until the merge"}.get(stage.type_, "")
    if stage.type_ in ("script", "tool"):
        parts_command = [str(x) for x in stage.command or []]
        skripte = [Path(x).name for x in parts_command if x.endswith((".py", ".sh", ".js", ".ts"))]
        command = (skripte or [Path(x).name for x in parts_command[:1]] or [""])[0]
        notice = "code computes without a model" + (f": {command}" if command else "")
    if stage.type_ == "human":
        notice = {"acceptance_confirm": "Dirigent halts and waits; you confirm with dirigent approve",
                   "merge": "Dirigent waits; you merge, it observes the merge"}.get(stage.hold or "",
                                                                                        stage.raw.get("needs") or "")
    if notice:
        parts.append(("paragraph", notice))
    back = [f"{verdict} → {after}" for of, after, verdict in edges if of == stage.name]
    if back:
        parts.append(("footer", back))
    return parts


def _tier(stage: Stage) -> str:
    """Default tier of the standard catalog for stages in which roles work with a model."""
    if stage.type_ not in ("execution", "verdict", "swarm") or not stage.roles:
        return ""
    values = (json_read(STANDARD_CATALOG, {}) or {}).get("base_values") or {}
    return str(stage.raw.get("tier") or values.get(stage.name) or values.get("*") or "")


def _card_height(parts: list[tuple[str, Any]], width: float) -> float:
    h = 44.0
    for kind, value in parts:
        if kind == "marks":
            h += 24
        elif kind in ("chip", "lanes"):
            h += 23
        elif kind == "paragraph":
            h += 6 + 16 * len(_wrap(value, width - 24, 12))
        elif kind == "footer":
            h += 14 + 15 * len(value)
    return h + 12


EXECUTOR = [
    ("Claude Code", "writes and executes", ["Claude Haiku", "Claude Sonnet", "Claude Opus"]),
    ("Codex", "writes and executes", ["GPT models"]),
    ("OpenCode", "writes and executes", ["DeepSeek", "Gemini", "Qwen", "Kimi", "local (Ollama)"]),
    ("Model via API", "reads and judges", ["Anthropic", "OpenAI-compatible: DeepSeek, Gemini …"]),
    ("Script, tool", "code without a model", ["check command", "Calculations"]),
    ("Human", "Holds", ["you"]),
]


def _flow_chips(diagram: _Diagram, x: float, y: float, width: float, names: list[tuple[str, bool]],
                draw: bool = True) -> float:
    """Chips side by side with wrapping; returns the height used."""
    xx, yy = x, y
    for name, optional in names:
        b = _mono_width(name) + 14
        if xx > x and xx + b > x + width:
            xx, yy = x, yy + 25
        if draw:
            diagram.chip(xx, yy, name, optional)
        xx += b + 6
    return yy - y + 25 if names else 0


def _dirigent_band(diagram: _Diagram, y: float) -> float:
    """The Dirigent itself: fixed code above all stages, you on the right."""
    width = WIDTH - 2 * MARGIN
    you = 210
    b = width - you - GAP
    h = 150
    diagram.rect(MARGIN, y, b, h, 12, style="fill: var(--dirigent-light); stroke: var(--dirigent); stroke-width: 2")
    diagram.rect(MARGIN, y, b, 34, 12, style="fill: var(--dirigent)")
    diagram.rect(MARGIN, y + 22, b, 12, 0, style="fill: var(--dirigent)")
    diagram.text(MARGIN + 14, y + 23, "DIRIGENT · fixed code, no model", "h3", "fill: var(--bg)")
    tasks = [
        ("Flow", "stages, roles and ways back per package"),
        ("Model choice", "executor and model per role, fallback"),
        ("Gates", "check command, red before green, traceability"),
        ("Budget", "money and tokens per run, package, month"),
        ("State", "journal with hash chain and signature"),
        ("Concurrency", "roles and whole packages side by side"),
    ]
    column = (b - 28) / 2
    for k, (name, text) in enumerate(tasks):
        xx = MARGIN + 14 + (k % 2) * column
        yy = y + 48 + (k // 2) * 26
        diagram.text(xx, yy + 10, name, "small", "font-weight: 700")
        diagram.text(xx + 108, yy + 10, text, "small muted")
    yy = y + h - 26
    xx = MARGIN + 14
    for command in ("dirigent plan", "dirigent run", "dirigent wave", "dirigent approve", "dirigent status",
                   "dirigent analyze"):
        xx += diagram.chip(xx, yy, command) + 6
    # you
    x = MARGIN + b + GAP
    diagram.rect(x, y, you, h, 12, style="fill: var(--human-light); stroke: var(--human); stroke-width: 1.5")
    diagram.parts.append(f'<circle cx="{x + 30:.1f}" cy="{y + 30:.1f}" r="9" style="fill: var(--human)"/>')
    diagram.parts.append(f'<path d="M{x + 16:.1f},{y + 58:.1f} a14,14 0 0 1 28,0 z" style="fill: var(--human)"/>')
    diagram.text(x + 54, y + 34, "You", "h3")
    lines = ["Set backlog, budget and", "strictness; confirm the", "acceptance and merge. The",
              "Dirigent asks only at holds", "and reports back."]
    for k, line in enumerate(lines):
        diagram.text(x + 14, y + 78 + k * 15, line, "small muted")
    diagram.arrow([(x - 2, y + h / 2), (MARGIN + b + 4, y + h / 2)])
    return y + h


def _link(diagram: _Diagram, y: float) -> float:
    """What goes back and forth between the Dirigent and the roles."""
    middle = WIDTH / 2
    diagram.arrow([(middle - 160, y + 2), (middle - 160, y + 34)])
    diagram.arrow([(middle + 160, y + 34), (middle + 160, y + 2)])
    diagram.text(middle - 172, y + 22, "assignment per role: role text, package, write area, model", "small muted",
              "text-anchor: end")
    diagram.text(middle + 172, y + 22, "result: files, verdict, findings, costs; the code checks", "small muted")
    return y + 40


def _models_and_parallel(diagram: _Diagram, y: float) -> float:
    width = (WIDTH - 2 * MARGIN - GAP) / 2
    # left: executors and models
    x = MARGIN
    content_h = 0.0
    for name, kind, models in EXECUTOR:
        content_h += max(_flow_chips(diagram, 0, 0, width - 154, [(m, False) for m in models], False), 30) + 4
    h_left = 46 + content_h + 54
    # right: at the same time
    h_right = 46 + 20 + 3 * 30 + 6 + 4 * 34 + 4
    h = max(h_left, h_right)
    for xx, title, color in ((x, "EVERY ROLE WITH ITS OWN MODEL", "dirigent"),
                             (x + width + GAP, "BUILDING BLOCKS RUN AT THE SAME TIME", "other")):
        diagram.rect(xx, y, width, h, 12, style=f"fill: var(--card); stroke: var(--{color}); stroke-width: 1.5")
        diagram.rect(xx, y, width, 34, 12, style=f"fill: var(--{color})")
        diagram.rect(xx, y + 22, width, 12, 0, style=f"fill: var(--{color})")
        diagram.text(xx + 14, y + 23, title, "h3", "fill: var(--bg)")
    yy = y + 46
    for name, kind, models in EXECUTOR:
        diagram.text(x + 14, yy + 10, name, "small", "font-weight: 700")
        diagram.text(x + 14, yy + 24, kind, "mini muted")
        height = _flow_chips(diagram, x + 140, yy - 2, width - 154, [(m, False) for m in models])
        yy += max(height, 30) + 4
    yy += 8
    for k, line in enumerate(_wrap(
            "Which model a role gets is in the catalog per stage and tier (cheap, standard, "
            "strong); project and role can fix it. Only Claude Code has been tried for real so far.",
            width - 28, 12)):
        diagram.text(x + 14, yy + 10 + k * 15, line, "small muted")
    # right
    x2 = x + width + GAP
    yy = y + 46
    diagram.text(x2 + 14, yy + 10, "dirigent wave: packages with separate areas side by side", "small",
              "font-weight: 700")
    yy += 20
    stages = ["tests", "implementation", "evidence", "review", "acceptance"]
    for k, package in enumerate(("Package A", "Package B", "Package C")):
        diagram.text(x2 + 14, yy + 14, package, "mini muted")
        xx = x2 + 70
        for s in stages:
            b = _mono_width(s, 10.5) + 14
            diagram.mark(xx, yy + 1, s, "work" if s in ("tests", "implementation") else
                       "gate" if s == "evidence" else "verdict")
            xx += b + 5
        diagram.text(xx + 2, yy + 14, "own worktree", "mini muted")
        yy += 30
    yy += 6
    entries = [
        ("‖ Review", "specialist roles check at once, each with its own model"),
        ("≠ second check", "other model family than the implementation"),
        ("‖ swarm", "buyer panel: many instances at the same time"),
        ("↻ Ersatz", "model fails: another one, else a higher tier"),
    ]
    for mark, text in entries:
        diagram.mark(x2 + 14, yy, mark, "other")
        diagram.text(x2 + 132, yy + 13, text, "small muted")
        yy += 34
    return y + h


def _all_roles(diagram: _Diagram, y: float, first: str = "") -> float:
    packages = []
    names = sorted(p.name for p in STANDARD_FOLDER.iterdir() if (p / "package.json").exists())
    for name in sorted(names, key=lambda n: (n != first, n)):
        folder = STANDARD_FOLDER / name
        flow = Playbook.load(folder.name)
        packages.append((flow.name, [(("○ " if (flow.roles.get(r) or {}).get("optional") else "") + r,
                                      bool((flow.roles.get(r) or {}).get("optional"))) for r in flow.roles]))
    all_ = {n.lstrip("○ ") for _, roles in packages for n, _ in roles}
    diagram.text(MARGIN, y + 20, f"Roles in all bundled playbooks: {len(all_)}", "h3")
    diagram.text(MARGIN, y + 40, "dirigent roles-import takes over more role texts from the Workflow Plugin; "
              "a playbook adds roles of its own in package.json.", "small muted")
    y += 54
    width = (WIDTH - 2 * MARGIN - GAP) / 2
    position = []
    for k, (name, roles) in enumerate(packages):
        h = 44 + _flow_chips(diagram, 0, 0, width - 24, roles, False) + 10
        position.append(h)
    for r in range(0, len(packages), 2):
        height = max(position[r:r + 2])
        for k in range(r, min(r + 2, len(packages))):
            name, roles = packages[k]
            x = MARGIN + (k % 2) * (width + GAP)
            diagram.rect(x, y, width, height, 12, "card")
            diagram.text(x + 14, y + 24, f"{name} · {len(roles)} roles", "h3")
            _flow_chips(diagram, x + 12, y + 36, width - 24, roles)
        y += height + 16
    return y


def svg(flow: Playbook) -> str:
    """Image in the style of the Workflow Plugin: at the top the Dirigent as control, below it the stages as
    cards in a snake line, then models and concurrency, legend and all roles."""
    diagram = _Diagram()
    edges = ways_back(flow)
    y = MARGIN
    diagram.text(MARGIN, y + 30, f"The Dirigent and the playbook {flow.name}", "title")
    description = str(flow.raw.get("description") or "")
    diagram.text(MARGIN, y + 56, "Fixed code steers, roles work with models of your choice, building blocks run "
              "side by side", "subtitle")
    y += 82
    y = _dirigent_band(diagram, y)
    y = _link(diagram, y + 4) + 8
    # cards
    width = (WIDTH - 2 * MARGIN - (COLUMNS - 1) * GAP) / COLUMNS
    stages = flow.stages
    contents = [_card_content(flow, s, edges, width) for s in stages]
    rows = [list(range(i, min(i + COLUMNS, len(stages)))) for i in range(0, len(stages), COLUMNS)]
    position: dict[int, tuple[float, float, float]] = {}
    for r, row in enumerate(rows):
        height = max(_card_height(contents[i], width) for i in row)
        for pos, i in enumerate(row):
            column_no = pos if r % 2 == 0 else COLUMNS - 1 - pos
            position[i] = (MARGIN + column_no * (width + GAP), y, _card_height(contents[i], width))
        y += height + 44
    for i, stage in enumerate(stages):
        x, top, h = position[i]
        color = TYPES.get(stage.type_, ("work", ""))[0]
        stroke = "; stroke-dasharray: 6 4" if _optional(flow, stage) else ""
        diagram.rect(x, top, width, h, 12, style=f"fill: var(--card); stroke: var(--{color}); stroke-width: 1.5{stroke}")
        diagram.rect(x, top, width, 34, 12, style=f"fill: var(--{color})")
        diagram.rect(x, top + 22, width, 12, 0, style=f"fill: var(--{color})")
        diagram.text(x + 14, top + 23, f"{i + 1} {stage.name.upper().replace('_', ' ')}", "h3",
                  "fill: var(--bg)")
        yy = top + 44
        for kind, value in contents[i]:
            if kind == "marks":
                xx = x + 12
                for content, mcolor in value:
                    xx += diagram.mark(xx, yy, content, mcolor) + 6
                yy += 24
            elif kind == "chip":
                name, optional = value
                diagram.chip(x + 12, yy, name, optional, width - 24)
                yy += 23
            elif kind == "lanes":
                half = (width - 24 - 6) / 2
                for k, (name, optional) in enumerate(value):
                    diagram.chip(x + 12 + k * (half + 6), yy, name, optional, half)
                yy += 23
            elif kind == "paragraph":
                yy += 6
                for line in _wrap(value, width - 24, 12):
                    diagram.text(x + 12, yy + 10, line, "small muted")
                    yy += 16
            elif kind == "footer":
                yy += 6
                diagram.parts.append(f'<line x1="{x + 12:.1f}" y1="{yy:.1f}" x2="{x + width - 12:.1f}" y2="{yy:.1f}" '
                                  'style="stroke: var(--line)"/>')
                yy += 8
                for line in value:
                    diagram.text(x + 12, yy + 10, "↩ " + line, "mini muted")
                    yy += 15
        if i + 1 < len(stages):
            nx, ntop, nh = position[i + 1]
            if abs(ntop - top) < 1:
                if nx > x:
                    diagram.arrow([(x + width, top + 17), (nx - 2, ntop + 17)])
                else:
                    diagram.arrow([(x, top + 17), (nx + width + 2, ntop + 17)])
            else:
                diagram.arrow([(x + width / 2, top + h), (nx + width / 2, ntop - 2)])
    y = _models_and_parallel(diagram, y) + 28
    # legend
    legend = [(TYPES[k][0], TYPES[k][1]) for k in ("execution", "verdict", "gate", "human", "external_effect")]
    legend.append(("other", "‖ at the same time, each its own model; ≠ other model or family."))
    column = (WIDTH - 2 * MARGIN) / 2
    lines_legend = -(-len(legend) // 2)
    diagram.rect(MARGIN, y, WIDTH - 2 * MARGIN, lines_legend * 30 + 52, 12, "card")
    for i, (color, text) in enumerate(legend):
        x = MARGIN + 16 + (i % 2) * column
        yy = y + 14 + (i // 2) * 30
        diagram.rect(x, yy, 22, 18, 5, style=f"fill: var(--{color}-light); stroke: var(--{color}); stroke-width: 1.5")
        diagram.text(x + 32, yy + 13, text, "small")
    yy = y + 14 + lines_legend * 30
    diagram.chip(MARGIN + 16, yy, "role")
    diagram.text(MARGIN + 16 + _mono_width("role") + 24, yy + 14, "role: step of its own with its own assignment and model", "small")
    diagram.chip(MARGIN + 16 + column, yy, "○ role", True)
    diagram.text(MARGIN + 16 + column + _mono_width("○ role") + 24, yy + 14,
              "optional role, switch on in the project file; 🌐 with network", "small")
    y += lines_legend * 30 + 52 + 28
    y = _all_roles(diagram, y, flow.name) + 8
    diagram.text(WIDTH - MARGIN, y, f"Generated by dirigent diagram from dirigent/playbooks/{flow.name}/package.json",
              "mini muted", "text-anchor: end")
    height = y + 20
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height:.0f}" '
            f'viewBox="0 0 {WIDTH} {height:.0f}" role="img" aria-labelledby="title desc">\n'
            f'<title id="title">Playbook {escape(flow.name)}</title>\n'
            f'<desc id="desc">{escape(description or "stages, roles, gates and ways back")}</desc>\n'
            f'<style>{STYLE}</style>\n<defs><marker id="tip" viewBox="0 0 10 10" refX="9" refY="5" '
            'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
            '<path d="M0,0 L10,5 L0,10 z" style="fill: var(--muted)"/></marker></defs>\n'
            f'<rect width="{WIDTH}" height="{height:.0f}" class="bg"/>\n')
    return head + "\n".join(diagram.parts) + "\n</svg>\n"
