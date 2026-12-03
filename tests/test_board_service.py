"""Local overview with buttons."""

from __future__ import annotations

import threading
import urllib.error
import urllib.parse
import urllib.request

from dirigent import stop
from dirigent.board_service import Service, server

HEAD = {"Host": "127.0.0.1:8765"}


def _post(service, action, **fields):
    body = urllib.parse.urlencode({"token": service.token, **fields}).encode()
    return service.edit("POST", f"/{action}", {**HEAD, "Origin": "http://127.0.0.1:8765"}, body)


def test_page_shows_buttons_and_approval_works(machine, project):
    m = machine()
    assert m.run("P-001").result == "waits"
    service = Service(["demo"])
    status, _, text = service.edit("GET", "/", HEAD)
    assert status == 200 and 'action="/approve"' in text and service.token in text and 'action="/stop"' in text
    assert text.count("<h2>") == 3  # still exactly three blocks
    status, head, _ = _post(service, "approve", project="demo", package="P-001")
    assert status == 303 and "accepted" in urllib.parse.unquote(head["Location"])
    approval = [e for e in project.journal.read() if e["kind"] == "approval"][-1]
    assert approval["origin"] == {"source": "board"}


def test_stop_and_next(project):
    service = Service(["demo"])
    assert _post(service, "stop", project="demo")[0] == 303
    assert stop.stop_active("demo")
    assert "Resume" in service.edit("GET", "/", HEAD)[2]
    _post(service, "resume", project="demo")
    assert not stop.stop_active("demo")


def test_without_chars_or_of_foreign_origin_refused(project):
    service = Service(["demo"])
    assert service.edit("POST", "/stop", HEAD, b"project=demo&token=wrong")[0] == 403
    assert service.edit("POST", "/stop", {"Host": "malicious.example:8765"},
                             f"projekt=demo&token={service.token}".encode())[0] == 403
    assert service.edit("POST", "/stop", {**HEAD, "Origin": "https://malicious.example"},
                             f"projekt=demo&token={service.token}".encode())[0] == 403
    assert service.edit("GET", "/stop?project=demo", HEAD)[0] == 404
    assert not stop.stop_active("demo")


def test_foreign_project_and_unattended(project, monkeypatch):
    service = Service(["demo"])
    _, head, _ = _post(service, "stop", project="other")
    assert "Not executed" in urllib.parse.unquote(head["Location"])
    _post(service, "stop", project="demo")
    monkeypatch.setenv("DIRIGENT_UNATTENDED", "1")
    _, head, _ = _post(service, "resume", project="demo")
    assert "Not executed" in urllib.parse.unquote(head["Location"]) and stop.stop_active("demo")


def test_server_on_localhost(project):
    service = Service(["demo"], port=0)
    httpd = server(service)
    assert httpd.server_address[0] == "127.0.0.1"
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        answer = urllib.request.urlopen(f"http://127.0.0.1:{service.port}/", timeout=10)
        text = answer.read().decode()
        assert "What is next?" in text
        assert answer.headers["X-Frame-Options"] == "DENY"
    finally:
        httpd.shutdown()
        httpd.server_close()


def _message(head):
    return urllib.parse.unquote(head["Location"])


def test_main_page_linked_control_and_register(project):
    service = Service(["demo"])
    text = service.edit("GET", "/", HEAD)[2]
    assert 'href="/project?name=demo"' in text and 'href="/setup"' in text
    assert text.count("<h2>") == 3  # the main page stays at three blocks


def test_control_page_shows_settings_and_buttons(project):
    service = Service(["demo"])
    status, _, text = service.edit("GET", "/project?name=demo", HEAD)
    assert status == 200
    for part in ('action="/ready"', 'action="/plan"', 'action="/run"', 'action="/report"', 'action="/budget"',
                 "Check command", "Main branch", "Strictness"):
        assert part in text
    assert service.edit("GET", "/project?name=other", HEAD)[0] == 404


def test_plan_report_and_preflight_check_show_result(project):
    service = Service(["demo"])
    status, head, _ = _post(service, "plan", project="demo", back="/project?name=demo")
    assert status == 303 and head["Location"].startswith("/project?name=demo&message=")
    assert "nothing started" in _message(head)
    text = service.edit("GET", "/project?name=demo", HEAD)[2]
    assert "Estimate:" in text and "Nothing was started." in text
    _post(service, "report", project="demo", back="/project?name=demo")
    assert "Daily report" in service.edit("GET", "/project?name=demo", HEAD)[2]
    _, head, _ = _post(service, "ready", project="demo", check_command="no", back="/project?name=demo")
    assert "demo:" in _message(head)
    assert "Preflight check" in service.edit("GET", "/project?name=demo", HEAD)[2]


def test_budget_save_and_wrong_amount(project):
    from dirigent.project import directory

    service = Service(["demo"])
    _post(service, "budget", project="demo", run="5,5", month="40", unit="EUR")
    assert directory()["demo"]["budget"] == {"run": 5.5, "month": 40.0, "unit": "EUR"}
    _, head, _ = _post(service, "budget", project="demo", run="much")
    assert "is not a number" in _message(head)


def test_run_starts_in_background_not_at_not_off(project, monkeypatch):
    from dirigent import control

    started = []
    monkeypatch.setattr(control.subprocess, "Popen", lambda command, **kw: started.append(command))
    service = Service(["demo"])
    _, head, _ = _post(service, "run", project="demo")
    assert "started in the background" in _message(head)
    assert started and started[0][-2:] == ["run", "demo"]
    _post(service, "stop", project="demo")
    _, head, _ = _post(service, "run", project="demo")
    assert "emergency stop" in _message(head) and len(started) == 1


def test_project_register(project, tmp_path):
    from dirigent.project import directory

    service = Service(["demo"])
    assert service.edit("GET", "/setup", HEAD)[0] == 200
    folder = tmp_path / "new"
    folder.mkdir()
    _, head, _ = _post(service, "register", name="new", path=str(folder), run="3", back="/setup")
    assert head["Location"].startswith("/setup?") and "new registered" in _message(head)
    assert directory()["new"]["budget"]["run"] == 3.0 and "new" in service.names
    _, head, _ = _post(service, "register", name="x y", path=str(folder))
    assert "name only" in _message(head)
    _, head, _ = _post(service, "register", name="z", path=str(tmp_path / "missing"))
    assert "does not exist" in _message(head)


def test_back_only_on_own_pages(project):
    service = Service(["demo"])
    _, head, _ = _post(service, "stop", project="demo", back="https://malicious.example/")
    assert head["Location"].startswith("/?message=")


def test_pages_let_self_not_embed(project):
    service = Service(["demo"], port=8765, token="t")
    _, head, _ = service.edit("GET", "/", HEAD)
    assert head["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in head["Content-Security-Policy"]
