"""Local overview with buttons: ``dirigent overview`` (same as ``dirigent board --serve``).

The page runs only on 127.0.0.1. The main page keeps to the three blocks of the
board and can approve a hold, stop one project (or all) and lift the
emergency stop. Per project there is a page “Control and settings” with
preflight check, plan, run in the background, daily report and budget; plus a page for
registering new projects. Everything goes through the same functions as the command line;
the journal stays the source.

Protection against foreign pages in the same browser:

- Every action needs the token that is created at random at start and appears only
  in the delivered page.
- The ``Host`` header must be the own address (against DNS rebinding), and so must a
  ``Origin`` that is sent along.
- Actions only via POST; GET only reads.

An unattended process cannot lift the emergency stop here either
(``DIRIGENT_UNATTENDED``).
"""

from __future__ import annotations

import hmac
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

from pathlib import Path

from . import report, board, control, stop
from .backlog import find
from .common import DirigentError
from .machine import Machine
from .project import Project, register, directory


class Service:
    def __init__(self, names: list[str] | None = None, port: int = 8765, token: str | None = None, directory_=None):
        self.names = names
        self.port = port
        self.token = token or secrets.token_urlsafe(24)
        self.directory = directory_
        self.result: dict[str, tuple[str, list[str]]] = {}  # last result per project: (title, lines)

    # --- Helpers --------------------------------------------------------------

    def projects(self) -> list[Project]:
        return [Project.load(n) for n in (self.names or list(directory()))]

    def _machine(self, name: str) -> Machine:
        if name not in [p.name for p in self.projects()]:
            raise DirigentError(f"project {name!r} does not belong to this overview")
        return Machine(Project.load(name), directory=self.directory)

    def _host_allowed(self, head: dict[str, str]) -> bool:
        allowed = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}
        if head.get("host", "").lower() not in allowed:
            return False
        origin = head.get("origin")
        if origin and origin.lower() not in {f"http://{h}" for h in allowed}:
            return False
        return True

    def page(self, message: str | None = None) -> str:
        machines = []
        for project in self.projects():
            m = Machine(project, directory=self.directory)
            m.observe()
            machines.append(m)
        return board.generate(machines, token=self.token, message=message)

    # --- Requests -------------------------------------------------------------

    def edit(self, method: str, path: str, head: dict[str, str], body: bytes = b"") -> tuple[int, dict[str, str], str]:
        head = {k.lower(): v for k, v in head.items()}
        if not self._host_allowed(head):
            return 403, {}, "foreign host or foreign origin"
        url = urlparse(path)
        query = parse_qs(url.query)
        message = (query.get("message") or [None])[0]
        # Do not allow embedding in foreign pages (finding S-07, clickjacking).
        html_head = {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
                     "X-Frame-Options": "DENY", "Content-Security-Policy": "frame-ancestors 'none'",
                     "Referrer-Policy": "no-referrer"}
        if method == "GET" and url.path == "/":
            return 200, html_head, self.page(message)
        if method == "GET" and url.path == "/project":
            try:
                return 200, html_head, self.project_page((query.get("name") or [""])[0], message)
            except DirigentError as error:
                return 404, {}, str(error)
        if method == "GET" and url.path == "/setup":
            return 200, html_head, self.setup_page(message)
        if method != "POST":
            return 404, {}, "not found"
        fields = {k: v[0] for k, v in parse_qs(body.decode("utf-8", errors="replace")).items()}
        if not hmac.compare_digest(fields.get("token", ""), self.token):
            return 403, {}, "token missing or wrong"
        try:
            message = self.action(url.path.strip("/"), fields)
        except DirigentError as error:
            message = f"Not executed: {error}"
        back = fields.get("back", "/")
        if back not in ("/", "/setup") and not back.startswith("/project?name="):
            back = "/"
        separator = "&" if "?" in back else "?"
        return 303, {"Location": back + separator + "message=" + quote(message)}, ""

    def action(self, name: str, fields: dict[str, str]) -> str:
        project = fields.get("project", "")
        if name == "approve":
            package = fields.get("package", "")
            result = self._machine(project).approve(package, fields.get("decision") or None,
                                                        origin={"source": "board"})
            return f"{project} {package}: {result}"
        if name == "stop":
            if project:
                not_ = stop.stop([self._machine(project).project], all_=False, reason="Board")
            else:
                not_ = stop.stop(self.projects(), all_=True, reason="Board")
            target = project or "all projects"
            if not_:
                return f"stop set for {target}; {len(not_)} process(es) could not be halted"
            return f"stop set for {target}"
        if name == "resume":
            if project:
                stop.lift([self._machine(project).project], all_=False)
            else:
                stop.lift(self.projects(), all_=True)
            return f"emergency stop lifted for {project or 'all projects'}"
        if name == "ready":
            m = self._machine(project)
            package = find(m.packages(), fields["package"]) if fields.get("package") else m.pull()
            lines, obstacles = control.preflight_lines(m, package, check_command=fields.get("check_command") == "yes")
            self.result[project] = ("Preflight check", lines)
            return f"{project}: " + ("ready" if not obstacles else f"{len(obstacles)} obstacle(s)")
        if name == "plan":
            m = self._machine(project)
            package = find(m.packages(), fields["package"]) if fields.get("package") else m.pull()
            if package is None:
                return f"{project}: no package ready to start"
            self.result[project] = (f"Plan {package.id}", control.plan_lines(m, package))
            return f"{project}: plan for {package.id} created (nothing started)"
        if name == "run":
            m = self._machine(project)
            if stop.stop_active(project):
                raise DirigentError("emergency stop is active; first “Resume”")
            log = control.run_in_background(project, fields.get("package") or None)
            self.result[project] = ("Run started", [f"Output log: {log}",
                                                         "The overview shows the state as soon as the run writes steps."])
            return f"{m.project.name}: run started in the background"
        if name == "report":
            m = self._machine(project)
            self.result[project] = ("Daily report", report.daily_report(m).splitlines())
            return f"{project}: daily report created"
        if name == "budget":
            self._machine(project)
            budget = {"run": _amount(fields.get("run")), "month": _amount(fields.get("month")),
                      "unit": (fields.get("unit") or "USD").strip()[:8]}
            register(project, Path(directory()[project]["path"]), budget)
            return f"{project}: budget saved"
        if name == "register":
            new = (fields.get("name") or "").strip()
            path = Path((fields.get("path") or "").strip()).expanduser()
            if not new or not new.replace("-", "").replace("_", "").isalnum():
                raise DirigentError("name only of letters, digits, - and _")
            if not path.is_dir():
                raise DirigentError(f"folder {path} does not exist")
            budget = None
            if fields.get("run") or fields.get("month"):
                budget = {"run": _amount(fields.get("run")), "month": _amount(fields.get("month")),
                          "unit": (fields.get("unit") or "USD").strip()[:8]}
            register(new, path, budget)
            if self.names is not None and new not in self.names:
                self.names.append(new)
            return f"{new} registered: {path.resolve()}"
        raise DirigentError(f"unknown action {name!r}")

    # --- Pages ----------------------------------------------------------------

    @staticmethod
    def _knowledge_section(m: Machine) -> str:
        """Knowledge graph as a table per lesson, Mermaid source to expand (DI-61). Without JavaScript."""
        from . import knowledge_graph

        e = board._e
        try:
            g = knowledge_graph.build(m, with_words=False)
        except DirigentError as error:
            return f"<section><h2>Knowledge graph</h2><p>Not built: {e(str(error))}</p></section>"
        lines = knowledge_graph.summary(g)
        if not lines:
            return ("<section><h2>Knowledge graph</h2><p class=\"muted\">No lessons yet. They arise from the retro, "
                    "recurring findings or with <code>dirigent lesson</code>.</p></section>")
        table = "".join(
            f"<tr><th>{e(z['lesson'])}</th><td>{e(z['status'])}</td><td>{e(z['applies'])}</td>"
            f"<td>{e(', '.join(z['files']) or '–')}</td><td>{e(', '.join(z['findings']) or '–')}</td>"
            f"<td>{e(', '.join(z['used_in']) or '–')}</td></tr>" for z in lines)
        return ("<section><h2>Knowledge graph</h2><table><tr><th>Lesson</th><th>Status</th><th>applies</th><th>concerns</th>"
                f"<th>from finding</th><th>used in</th></tr>{table}</table>"
                f"<details><summary>Als Mermaid</summary><pre>{e(g.mermaid())}</pre></details>"
                "<p class=\"muted\">A graph is a view, not a source: it is rebuilt from the journal and "
                "<code>lessons.jsonl</code>.</p></section>")

    def project_page(self, name: str, message: str | None = None) -> str:
        m = self._machine(name)
        e = board._e
        p = m.project
        settings = p.settings
        budget = p.budget
        lines = [
            ("Folder", str(p.path)),
            ("Playbook", settings.get("playbook", "software")),
            ("Main branch", p.main_branch),
            ("Check command", " ".join(settings.get("check_command") or []) or "missing"),
            ("Strictness", str(m.strictness())),
            ("Time limit per step", f"{settings['timeout_seconds']} s" if settings.get("timeout_seconds") else "default"),
            ("Open pull request", "yes" if (settings.get("pull_request") or {}).get("open") else "no"),
            ("Backlog", settings.get("backlog") or "docs/backlog.csv"),
            ("Locked paths", ", ".join(settings.get("locked_paths") or []) or "no"),
        ]
        table = "".join(f"<tr><th>{e(k)}</th><td>{e(v)}</td></tr>" for k, v in lines)
        t = self.token
        f = board._shape
        to = {"project": name, "back": f"/project?name={name}"}
        buttons = (
            f(t, "ready", {**to, "check_command": "no"}, "Preflight check")
            + f(t, "ready", {**to, "check_command": "yes"}, "Preflight check with check command")
            + f(t, "plan", to, "Plan for the next package")
            + f(t, "run", to, "Start run (next package)")
            + f(t, "report", to, "Daily report")
            + (f(t, "resume", to, "Resume (lift the emergency stop)") if stop.stop_active(name)
               else f(t, "stop", to, "Stop", class_="danger"))
        )
        result = ""
        if name in self.result:
            title, content = self.result[name]
            result = f"<section><h2>{e(title)}</h2><pre>{e(chr(10).join(content))}</pre></section>"
        budget_shape = (
            f'<form method="post" action="/budget" class="setting"><input type="hidden" name="token" value="{e(t)}">'
            f'<input type="hidden" name="project" value="{e(name)}"><input type="hidden" name="back" value="/project?name={e(name)}">'
            f'<label>per run <input name="run" inputmode="decimal" value="{e(budget.get("run") or "")}"></label>'
            f'<label>per month <input name="month" inputmode="decimal" value="{e(budget.get("month") or "")}"></label>'
            f'<label>Unit <input name="unit" value="{e(budget.get("unit") or "USD")}" size="5"></label>'
            "<button>Save budget</button></form>"
        )
        knowledge = self._knowledge_section(m)
        parts = [
            '<!doctype html><html lang="en"><head><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f"<title>{e(name)} · control</title><style>{board.STYLE}{EXTRA_STYLE}</style></head><body>",
            f'<h1><a href="/">Overview</a> › {e(name)} · control and settings</h1>',
        ]
        if message:
            parts.append(f'<p class="message">{e(message)}</p>')
        parts.append(f'<main><section><h2>Actions</h2><p class="muted">Preflight check and plan start nothing. '
                     f'“Start run” runs in the background up to the next hold.</p>{buttons}</section>'
                     f"<section><h2>Budget</h2>{budget_shape}</section>{result}"
                     f'<section><h2>Settings</h2><table>{table}</table><p class="muted">Change in '
                     f'<code>.claude/workflow.json</code> in the project (applies from the main branch).</p></section>{knowledge}</main>')
        parts.append("</body></html>")
        return "\n".join(parts)

    def setup_page(self, message: str | None = None) -> str:
        e = board._e
        parts = [
            '<!doctype html><html lang="en"><head><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f"<title>Register a project</title><style>{board.STYLE}{EXTRA_STYLE}</style></head><body>",
            '<h1><a href="/">Overview</a> › Register a project</h1>',
        ]
        if message:
            parts.append(f'<p class="message">{e(message)}</p>')
        parts.append(
            f'<main><section><h2>New project</h2><form method="post" action="/register" class="setting">'
            f'<input type="hidden" name="token" value="{e(self.token)}"><input type="hidden" name="back" value="/setup">'
            '<label>Name <input name="name" required placeholder="demo"></label>'
            '<label>Folder <input name="path" required size="40" placeholder="/home/me/code/demo"></label>'
            '<label>Budget per run <input name="run" inputmode="decimal" size="6" placeholder="10"></label>'
            '<label>per month <input name="month" inputmode="decimal" size="6"></label>'
            '<label>Unit <input name="unit" value="USD" size="5"></label>'
            "<button>Register</button></form>"
            '<p class="muted">Without a value a budget of 10 USD per run applies. Then create '
            '<code>.claude/workflow.json</code> with the check command in the project folder (see docs/usage.md).</p>'
            "</section></main></body></html>")
        return "\n".join(parts)


EXTRA_STYLE = """
h1 a { color: inherit; } pre { white-space: pre-wrap; font-size: 13px; }
.setting { display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: end; }
.setting label { display: flex; flex-direction: column; font-size: 13px; color: var(--muted); }
.setting input { font: inherit; padding: 2px 6px; border: 1px solid var(--edge); border-radius: 6px; background: var(--card); color: var(--text); }
th { width: 40%; color: var(--muted); font-weight: 400; }
"""


def _amount(value: str | None) -> float | None:
    if not value or not value.strip():
        return None
    try:
        return float(value.replace(",", ".").strip())
    except ValueError:
        raise DirigentError(f"amount {value!r} is not a number") from None


def _handler(service: Service):
    class Handler(BaseHTTPRequestHandler):
        def _answers(self, method: str) -> None:
            length = min(int(self.headers.get("Content-Length") or 0), 64_000)
            body = self.rfile.read(length) if length else b""
            status, head, text = service.edit(method, self.path, dict(self.headers.items()), body)
            data = text.encode("utf-8")
            self.send_response(status)
            head.setdefault("Content-Type", "text/plain; charset=utf-8")
            head["X-Frame-Options"] = "DENY"
            head["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'"
            for k, v in head.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            self._answers("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._answers("POST")

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass

    return Handler


def server(service: Service) -> HTTPServer:
    """One thread, one request after the other: actions never run at the same time."""
    httpd = HTTPServer(("127.0.0.1", service.port), _handler(service))
    service.port = httpd.server_address[1]
    return httpd
