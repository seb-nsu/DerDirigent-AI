"""Handoff after every package run in the fixed header format (DI-56).

The format is the same one a Claude Code session writes with the skill
``uebergabe`` and reads with ``weiter``: a file
``<notes_dir>/handoff/<YYYY-MM-DD>-dirigent-<package>.md`` and a pointer
``CURRENT.md``. So a fresh session in the morning finds the state of a
night run without asking. The text comes only from journal and
state, not from a model. Switch off with ``"handoff": {"off": true}``.

The closing names one of five fixed words (from the Scrum rules):
Done, Partly done, Not done, Already done, Duplicate.

``"handoff": {"format": "de"}`` writes the same format with German labels to
``<notes_dir>/uebergabe/`` and ``AKTUELL.md``, as the German session plugin reads it.
Without the setting this happens when ``uebergabe/`` already exists.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .common import now, text_write

if TYPE_CHECKING:
    from .machine import RunResult, Machine

COMPLETION = {
    "completed": "Done",
    "waits": "Partly done",
    "blocked": "Not done",
    "stopped": "Not done",
    "limited": "Not done",
    "obstacle": "Not done",
}


def closing_word(result: str) -> str:
    return COMPLETION.get(result, "Not done")


def _check_command(evidence: dict[str, Any] | None, commit: str | None) -> str:
    if not evidence or not commit or evidence.get("commit") != commit:
        return "not run"
    return "green" if evidence.get("result") == "passed" else "red"


def text(machine: "Machine", result: "RunResult") -> str:
    package_id = result.package or ""
    ps = machine.package_state(package_id)
    events = [e for e in machine.events() if e.get("package") == package_id]
    commit = ps.get("state_commit") or next(
        (e.get("commit") for e in reversed(events) if e.get("kind") == "step_finished" and e.get("commit")), None)
    evidence = ps.get("last_evidence")
    paths: list[str] = []
    for e in events:
        for path in e.get("paths") or []:
            if path not in paths:
                paths.append(path)
    waits = ps.get("waits") or {}
    date = now().date().isoformat()
    lines = [
        f"# Handoff {date} – Dirigent, package {package_id}",
        "",
        f"- Snapshot: `{(commit or 'no commit')[:12]}` on `{machine.branch(package_id)}`",
        f"- Phase: {ps.get('stage') or 'not started'} (Dirigent, playbook {machine.flow.name})",
        "- Working directory: clean",
        f"- Check command: `{_command(machine)}` → {_check_command(evidence, commit)}",
        f"- State: {ps.get('state') or 'in progress'}",
        "",
        "## Changed",
        "",
    ]
    lines += [f"- `{p}`" for p in paths[:40]] or ["- nothing"]
    lines += ["", "## Evidence", ""]
    evidence_items = [e for e in events if e.get("kind") == "evidence" and commit and e.get("commit") == commit]
    for e in evidence_items:
        target = f"`{e['file']}`" if e.get("file") else (e.get("reason") or e.get("command") or "")
        lines.append(f"- {e.get('evidence_kind')} for `{str(commit)[:12]}` → {e.get('result')}" + (f", {target}" if target else ""))
    if not evidence_items:
        lines.append("- none for this snapshot")
    lines += ["", "## Decisions", ""]
    approvals = [e for e in events if e.get("kind") == "approval" and (e.get("origin") or {}).get("source") != "dirigent"]
    lines += [f"- {e.get('reason')}: {e.get('decision') or 'approved'}, made by a human" for e in approvals[-5:]] or ["- none"]
    lines += ["", "## Closing", "", f"- {package_id}: {closing_word(result.result)} – {_single_line(result.text)}"]
    lines += ["", "## Open", ""]
    open_ = [b for b in (ps.get("findings") or {}).values() if b.get("status") == "open"]
    if waits:
        lines.append(f"- blocked: {_single_line(waits.get('text') or waits.get('reason') or '')}, "
                      f"needs: {_single_line(waits.get('needs') or 'decision of the human')}")
    lines += [f"- finding {b.get('key_id')}: {_single_line(str(b.get('case') or ''))}, owner: next run" for b in open_[:10]]
    if not waits and not open_:
        lines.append("- nothing")
    lines += ["", "## Next step", "", _next_step(machine, result, waits), ""]
    return "\n".join(lines)


def _command(machine: "Machine") -> str:
    command = machine.settings.get("check_command")
    return " ".join(command) if isinstance(command, list) else str(command or "not set")


def _single_line(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()[:300]


def _next_step(machine: "Machine", result: "RunResult", waits: dict[str, Any]) -> str:
    project = machine.project.name
    if waits.get("needs"):
        return f"{_single_line(waits['needs'])} (project {project}, package {result.package})."
    if result.result == "completed":
        return f"Review and merge the pull request of branch `{machine.branch(result.package or '')}`."
    return f"Read `dirigent status {project}`, fix the cause, then `dirigent run {project} {result.package}`."


# German labels of the same format, as the German session plugin reads them (``uebergabe``/``weiter``).
GERMAN = [
    ("# Handoff ", "# Übergabe "), (" – Dirigent, package ", " – Dirigent, Paket "),
    ("- Snapshot: ", "- Stand: "), ("` on `", "` auf `"), ("(Dirigent, playbook ", "(Dirigent, Ablaufpaket "),
    ("- Working directory: clean", "- Arbeitsverzeichnis: sauber"), ("- Check command: ", "- Prüfbefehl: "),
    ("- State: ", "- Zustand: "), ("## Changed", "## Geändert"), ("## Evidence", "## Belege"),
    ("## Decisions", "## Entscheidungen"), ("## Closing", "## Abschluss"), ("## Open", "## Offen"),
    ("## Next step", "## Nächster Schritt"), ("- nothing", "- nichts"), ("- none for this snapshot", "- keine für diesen Stand"), ("- none", "- keine"),
]
GERMAN_WORDS = {"Done": "Erledigt", "Partly done": "Teilweise erledigt", "Not done": "Nicht erledigt"}


def language(machine: "Machine") -> str:
    """``en`` or ``de``. Without a setting, German when the notes folder already has ``uebergabe/``."""
    chosen = (machine.settings.get("handoff") or {}).get("format")
    if chosen in ("en", "de"):
        return chosen
    notes = machine.project.path / str(machine.settings.get("notes_dir") or "docs")
    return "de" if (notes / "uebergabe").is_dir() else "en"


def _to_german(text: str) -> str:
    lines = []
    for line in text.split("\n"):
        for english, german in GERMAN:
            if line.startswith(english) or (english.startswith((" ", "`", "(")) and english in line):
                line = line.replace(english, german, 1)
        for english, german in GERMAN_WORDS.items():
            line = line.replace(f": {english} – ", f": {german} – ")
        lines.append(line)
    return "\n".join(lines)


def write(machine: "Machine", result: "RunResult") -> Path | None:
    if (machine.settings.get("handoff") or {}).get("off") or not result.package:
        return None
    german = language(machine) == "de"
    notes = machine.project.path / str(machine.settings.get("notes_dir") or "docs")
    folder = notes / ("uebergabe" if german else "handoff")
    short = re.sub(r"[^a-z0-9]+", "-", result.package.lower()).strip("-")
    name = f"{now().date().isoformat()}-dirigent-{short}"
    file = folder / f"{name}.md"
    content = text(machine, result)
    text_write(file, _to_german(content) if german else content)
    if german:
        text_write(folder / "AKTUELL.md", (
            "# Aktueller Stand\n\n"
            f"Neueste Übergabe: [{name}]({name}.md)\n\n"
            "Geschrieben vom Dirigenten nach einem Paketlauf. Eine frische Sitzung gleicht diese Übergabe mit dem "
            "Repository ab und nennt den nächsten Schritt.\n"))
    else:
        text_write(folder / "CURRENT.md", (
            "# Current state\n\n"
            f"Latest handoff: [{name}]({name}.md)\n\n"
            "Written by the Dirigent after a package run. A fresh session checks this handoff against the "
            "repository and names the next step.\n"))
    machine.e("handoff", package=result.package,
               file=str(file.relative_to(machine.project.path)).replace("\\", "/"))
    return file
