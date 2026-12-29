"""Ideas from openrig: usage limit, notification, redaction, strict playbooks,
verdict "incomplete", partial result, planning dial, user path, waves."""

from __future__ import annotations

import datetime as dt
import json
import shutil

import pytest

from test_plan import PLAN
from conftest import script_good, git

from dirigent import notification, common, usage_limit, redact, wave
from dirigent.playbook import STANDARD_FOLDER, Playbook
from dirigent.report import daily_report
from dirigent.common import DirigentError, now, time_text


def _backlog(folder, text):
    (folder / "docs" / "backlog.csv").write_text(text, encoding="utf-8")
    git(folder, "commit", "-qam", "Backlog")


# --- Nutzungsgrenze --------------------------------------------------------------------


def test_usage_limit_detect_and_reset_read():
    base = dt.datetime(2026, 11, 26, 10, 0, tzinfo=dt.timezone.utc)
    assert usage_limit.detect("Claude AI usage limit reached|1764158400")["until"] == "2025-11-26T12:00:00Z"
    assert usage_limit.detect("You've hit your usage limit. Try again in 2h 30m", base)["until"] == "2026-11-26T12:30:00Z"
    assert usage_limit.detect("HTTP 429 Too Many Requests, retry-after: 120", base)["until"] == "2026-11-26T10:02:00Z"
    berlin = usage_limit.detect("5-hour limit reached ∙ resets 4pm (Europe/Berlin)", base)
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo("Europe/Berlin")
        expected = "2026-11-26T15:00:00Z"
    except Exception:  # Windows without tzdata: reset unknown instead of wrong
        expected = None
    assert berlin["until"] == expected
    assert usage_limit.detect("limit reached, resets 4pm (Mars/Olympus)", base)["until"] is None
    assert usage_limit.detect("rate limited", base)["until"] is None
    # billing does not lift a reset
    assert usage_limit.detect("insufficient_quota: check your billing details") is None
    assert usage_limit.detect("alles gut") is None


def test_usage_limit_parks_and_running_after_the_reset_next(machine, project):
    until = time_text(now() + dt.timedelta(hours=2))
    script = script_good()
    script["steps"]["implementation.implementer"] = [{"status": "usage_limit", "reason": "usage limit reached", "until": until},
                                                  script["steps"]["implementation.implementer"][0]]
    m = machine(script)
    result = m.run("P-001")
    assert result.result == "waits"
    ps = m.package_state("P-001")
    assert ps["waits"]["reason"] == "usage_limit" and ps["waits"]["until"] == until
    assert ps["failures"] == {} and ps["rounds_total"] == 0
    finished = [e for e in project.journal.read() if e["kind"] == "step_finished" and e.get("status") == "usage_limit"]
    assert len(finished) == 1
    # no notification: the package does not need you
    assert not [e for e in project.journal.read() if e["kind"] == "notification"]
    # before the reset it stays parked
    assert m.run("P-001").result == "waits"
    common.set_clock(now() + dt.timedelta(hours=3))
    assert m.run("P-001").result == "waits"
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"
    approvals = [e for e in project.journal.read() if e["kind"] == "approval" and e.get("reason") == "usage_limit"]
    assert approvals and approvals[0]["origin"]["source"] == "dirigent"


# --- Notification and reminder --------------------------------------------------------


@pytest.fixture
def sent(home, monkeypatch):
    home.mkdir(parents=True, exist_ok=True)
    (home / "notification.json").write_text(json.dumps({"kind": "ntfy", "url": "https://ntfy.example/dirigent"}))
    listing = []
    monkeypatch.setattr(notification, "send", lambda target, title, text, important: listing.append((title, text, important)))
    return listing


def test_hold_notified_and_reminded_with_growing_gap(machine, project, sent):
    m = machine()
    assert m.run("P-001").result == "waits"
    assert len(sent) == 1 and "P-001 waits" in sent[0][0] and "acceptance" in sent[0][1]
    assert notification.remind(m) == []
    common.set_clock(now() + dt.timedelta(hours=25))
    assert len(notification.remind(m)) == 1
    assert notification.remind(m) == []  # the next one only after another 48 hours
    assert "overdue (1 reminder(s))" in daily_report(m)
    common.set_clock(now() + dt.timedelta(hours=49))
    assert len(notification.remind(m)) == 1
    assert m.package_state("P-001")["waits"]["reminders"] == 2
    assert len(sent) == 3


def test_notification_error_disturbs_the_flow_not(machine, project, sent, monkeypatch):
    def broken(*_):
        raise OSError("keine Verbindung")

    monkeypatch.setattr(notification, "send", broken)
    m = machine()
    assert m.run("P-001").result == "waits"
    message = [e for e in project.journal.read() if e["kind"] == "notification"]
    assert message and message[0]["result"] == "error"


def test_private_project_sends_no_text(machine, project_dir, project, sent):
    file = project_dir / "dirigent.json"
    data = json.loads(file.read_text())
    data["private"] = True
    file.write_text(json.dumps(data))
    git(project_dir, "commit", "-qam", "private")
    m = machine()
    m.run("P-001")
    assert sent and "\n" not in sent[0][1]


def test_only_https_except_local():
    assert notification.address_allowed("https://ntfy.sh/x")
    assert notification.address_allowed("http://localhost:8080/x")
    assert not notification.address_allowed("http://ntfy.sh/x")
    assert notification.due_from(0, 24, 168) == 24 and notification.due_from(3, 24, 168) == 24 + 48 + 96 + 168


# --- Redaction -------------------------------------------------------------------------


@pytest.mark.parametrize("raw", [
    "token ghp_" + "a" * 36,
    "Authorization: Bearer abcdefghijklmnop1234",
    "OPENAI_API_KEY=sk-proj-" + "x" * 24,
    "postgres://nutzer:geheimespasswort@db.example/x",
    "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----",
    '"client_secret": "a8f9e7d6c5b4"',
])
def test_redact_matches_credentials(raw):
    assert "[REDACTED]" in redact.text(raw)


@pytest.mark.parametrize("raw", [
    "commit 4f8be1e0c2f95587d398aba1090fe12ab34cd56e",
    "src/token/parser.py",
    "API_KEY=${API_KEY}",
    "Schritt 20261126:P-001:umsetzung:umsetzer:r0:v1:a-standard",
])
def test_redact_lets_key_ids_stand(raw):
    assert redact.text(raw) == raw


def test_journal_redacts(machine, project):
    m = machine()
    m.e("notice", text="Ausgabe: ghp_" + "b" * 36)
    assert "ghp_" not in json.dumps(project.journal.read()[-1])


# --- Strict check of the playbook ------------------------------------------------------


def test_typo_in_playbook_is_a_error_with_proposal(tmp_path):
    target = tmp_path / "software"
    shutil.copytree(STANDARD_FOLDER / "software", target)
    data = json.loads((target / "package.json").read_text())
    data["stages"][7]["parralel"] = True
    (target / "package.json").write_text(json.dumps(data))
    with pytest.raises(DirigentError, match="meant: 'parallel'"):
        Playbook.load(target)


def test_missing_role_text_is_a_error(tmp_path):
    target = tmp_path / "docs"
    shutil.copytree(STANDARD_FOLDER / "documentation", target)
    (target / "roles" / "facts.md").unlink()
    with pytest.raises(DirigentError, match="role text for facts missing"):
        Playbook.load(target)


def test_descriptive_fields_become_named():
    assert "stage.kind" in Playbook.load("software").notice_descriptive()


# --- Verdict "incomplete" and partial result -------------------------------------------


INCOMPLETE = {"note": 'Mir fehlt etwas.\n\n```json\n{"urteil": "unvollstaendig", "fehlt": ["Grenzwert für K1"]}\n```\n'}


def test_incomplete_holds_without_round_and_checks_after_approval_new(machine, project):
    script = script_good()
    script["steps"]["acceptance.reality-checker"] = [INCOMPLETE, script["steps"]["acceptance.reality-checker"][0]]
    m = machine(script)
    assert m.run("P-001").result == "waits"
    ps = m.package_state("P-001")
    assert ps["waits"]["reason"] == "incomplete" and "Grenzwert für K1" in ps["waits"]["text"]
    assert ps["rounds_total"] == 0
    m.approve("P-001")
    assert m.run("P-001").result == "waits"
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"


def test_partial_result_finished_honest(machine, project):
    script = script_good()
    script["steps"]["acceptance.reality-checker"] = [INCOMPLETE]
    m = machine(script)
    m.run("P-001")
    with pytest.raises(DirigentError, match="--missing"):
        m.approve("P-001", "partial")
    text = m.approve("P-001", "partial", missing="K2 Fehlerfall nicht belegt\n- Doku fehlt")
    assert "partial_results" in text
    ps = m.package_state("P-001")
    assert ps["partial"]["missing"] == ["K2 Fehlerfall nicht belegt", "Doku fehlt"] and not ps["waits"]
    document = (project.store / "partial_results" / "P-001.md").read_text(encoding="utf-8")
    assert "## Not delivered and why" in document and "P-001-F2: Doku fehlt" in document
    proposals = [e for e in project.journal.read() if e["kind"] == "backlog_proposal" and "partial_result" in e["source"]]
    assert len(proposals) == 2
    assert "Partly completed" in daily_report(m)


# --- Planning dial and user path -------------------------------------------------------


PLANNING_BACKLOG = (
    "id;story;akzeptanzkriterien;groesse;risiko;ziel;abhaengig;status;planung\n"
    'P-001;Summe zweier Zahlen;"K1 summe(2, 3) ergibt 5; Fehlerfall: Text statt Zahl löst TypeError aus";klein;niedrig;ja;;offen;P3\n'
)


def test_planning_p3_researched_and_checks_the_plan(machine, project_dir, project):
    _backlog(project_dir, PLANNING_BACKLOG)
    script = script_good()
    script["steps"]["research.researcher"] = [{"files": {"docs/planning/P-001-plan.md": PLAN}}]
    script["steps"]["plan_cross_check.cross_checker"] = [{"verdict": "viable", "reasoning": {"K1": "ok"}}]
    m = machine(script)
    assert m.run("P-001").result == "waits"
    stages = [e["stage"] for e in project.journal.read() if e["kind"] == "step_started"]
    assert stages[:2] == ["research", "plan_cross_check"]
    assert "blind_draft" not in stages


def test_planning_p1_lets_the_planning_off(machine, project):
    m = machine()
    m.run("P-001")
    stages = {e["stage"] for e in project.journal.read() if e["kind"] == "step_started"}
    assert not stages & {"research", "plan_cross_check", "blind_draft", "draft_comparison"}
    assert [z for z in m.plan(m.packages()[0]) if z["stage"] == "research"] == []


def test_unknown_planning_is_a_error(machine, project_dir):
    _backlog(project_dir, PLANNING_BACKLOG.replace(";P3\n", ";P9\n"))
    with pytest.raises(DirigentError, match="P9"):
        machine().packages()


def test_user_path_discards_what_the_acceptance_tried(machine, project):
    script = script_good()
    entry = dict(script["steps"]["acceptance.reality-checker"][0])
    entry["files"] = {"tried.txt": "Spur vom Ausprobieren\n"}
    entry["commands"] = ["python -c 'from calculator import summe; print(summe(2, 3))'"]
    script["steps"]["acceptance.reality-checker"] = [entry]
    m = machine(script)
    assert m.run("P-001").result == "waits"
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"
    assert not (m.workdir("P-001") / "tried.txt").exists()
    notices = [e["text"] for e in project.journal.read() if e["kind"] == "notice"]
    assert any("user path" in h for h in notices)


# --- Wellen ---------------------------------------------------------------------------


def test_overlap_is_rough():
    assert wave.overlap(["src/a/**"], ["src/a/b.py"])
    assert wave.overlap(["src/a*"], ["src/ab/c.py"])
    assert wave.overlap(["**"], ["docs/x.md"])
    assert not wave.overlap(["src/a/**", "tests/a/**"], ["src/b/**", "tests/b/**"])


WAVE_BACKLOG = (
    "id;story;akzeptanzkriterien;groesse;risiko;ziel;abhaengig;status;bereich\n"
    'W-1;Summe;"K1 summe; Fehlerfall: Text";klein;niedrig;ja;;offen;"calculator.py, tests/**"\n'
    'W-2;Doku;"K1 doku; Fehlerfall: leer";klein;niedrig;ja;;offen;docs/w2/**\n'
    'W-3;Mehr Summe;"K1 summe; Fehlerfall: Text";klein;niedrig;ja;;offen;calculator.py\n'
    'W-4;Ohne Bereich;"K1 x; Fehlerfall: y";klein;niedrig;ja;;offen;\n'
)


def test_wave_chooses_separate_areas(machine, project_dir, project):
    _backlog(project_dir, WAVE_BACKLOG)
    m = machine()
    chosen, skipped = wave.select(m, 3)
    assert [p.id for p in chosen] == ["W-1", "W-2"]
    assert any("W-3" in z and "W-1" in z for z in skipped)
    assert any("W-4" in z and "no area" in z for z in skipped)

    class Process:
        def __init__(self, command):
            self.command, self.returncode = command, 0

        def communicate(self):
            return f"done {self.command[-1]}\n", None

    results = wave.start(m, chosen, ["--without-preflight"], process=Process)
    assert results["W-2"] == {"code": 0, "output": "done --without-preflight"}
    assert [e for e in project.journal.read() if e["kind"] == "wave"][0]["packages"] == ["W-1", "W-2"]


def test_step_outside_of_package_area_becomes_discarded(machine, project_dir, project):
    _backlog(project_dir, WAVE_BACKLOG.replace('"calculator.py, tests/**"', "tests/**"))
    m = machine()
    assert m.run("W-1").result == "waits"
    ps = m.package_state("W-1")
    assert ps["waits"]["reason"] == "discarded" and "outside the package area: calculator.py" in ps["waits"]["text"]
    assert not (m.workdir("W-1") / "calculator.py").exists()


def test_wave_real_processes(machine, project_dir, project, tmp_path, monkeypatch):
    _backlog(project_dir, WAVE_BACKLOG)
    script = script_good()
    script["steps"]["implementation.implementer"] = [{"files": {"calculator.py": script["steps"]["implementation.implementer"][0]["files"]["calculator.py"]}}]
    script["calls"] = str(tmp_path / "calls.jsonl")
    file = tmp_path / "script.json"
    file.write_text(json.dumps(script))
    monkeypatch.setenv("DIRIGENT_MOCK", str(file))
    m = machine(script)
    chosen, _ = wave.select(m, 2)
    results = wave.start(m, chosen, ["--without-preflight"])
    assert set(results) == {"W-1", "W-2"}, results
    for package_id in results:
        assert m.package_state(package_id)["runs"], (package_id, results[package_id])
