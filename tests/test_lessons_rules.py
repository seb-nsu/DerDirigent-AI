"""DI-85: lessons with a detection rule and an expiry date."""

from __future__ import annotations

import datetime as dt
import json

import pytest

from dirigent import cli, common, lessons
from dirigent.common import DirigentError

from conftest import git

DAY = dt.datetime(2026, 12, 29, 12, 0, tzinfo=dt.timezone.utc)


def _chosen(project, text, **more):
    return [e["id"] for e in lessons.selection(lessons.snapshot(project), text, **more)]


def test_di85_k1_rule_decides_instead_of_the_keywords(project):
    lessons.new(project, "Sum with floats", keywords_listing=["total"])
    lessons.new(project, "Sum in the database", keywords_listing=["total"], detect=["path:src/db/**", "word:time zone"])
    assert _chosen(project, "total of numbers") == ["L-01"]
    assert _chosen(project, "total of numbers", files=["src/db/a/b.py"]) == ["L-02", "L-01"]
    assert _chosen(project, "Export with Time zone") == ["L-02"]
    assert _chosen(project, "time zones") == []
    lessons.new(project, "Use the API", detect=["word:api"])
    assert _chosen(project, "An API") == ["L-03"]  # too short for a keyword


def test_di85_k2_expired_lesson_leaves_the_assignment_until_confirmed_again(project):
    common.set_clock(DAY)
    lessons.new(project, "Sum with floats", keywords_listing=["total"])
    assert lessons.snapshot(project)["L-01"]["expires"] == "2027-06-27"
    common.set_clock(DAY + dt.timedelta(days=180))
    assert _chosen(project, "total of numbers") == ["L-01"]
    common.set_clock(DAY + dt.timedelta(days=181))
    assert _chosen(project, "total of numbers") == []
    lessons.status_set(project, "L-01", "confirmed")
    assert _chosen(project, "total of numbers") == ["L-01"]


def test_di85_k3_older_entries_without_the_fields_work_as_before(project):
    file = lessons.path(project)
    file.parent.mkdir(parents=True, exist_ok=True)
    line = {"format": 1, "id": "L-01", "kind": "lesson", "status": "confirmed", "applies": "Sum", "keywords": ["total"],
            "date": "2020-01-01T00:00:00Z"}
    file.write_text(json.dumps(line) + "\n", encoding="utf-8")
    assert _chosen(project, "total of numbers") == ["L-01"]


@pytest.mark.parametrize("values", [
    {"detect": ["src/**"]}, {"detect": ["path:"]}, {"detect": ["regex:.*"]}, {"detect": "path:x"},
    {"expires": "soon"}, {"expires": "2027-02-30"}])
def test_di85_k4_error_case_invalid_rule_or_date_is_refused(project, values):
    with pytest.raises(DirigentError):
        lessons.new(project, "Sum", **values)
    assert not lessons.path(project).exists()


def test_di85_k4_error_case_unreadable_values_in_the_file_never_apply(project):
    entry = lessons.new(project, "Sum", keywords_listing=["total"])
    for broken in ({"expires": "someday"}, {"detect": ["nonsense"]}):
        assert lessons.selection({"L-01": {**entry, **broken}}, "total of numbers", files=["sum.py"]) == []


def test_di85_k4_error_case_valid_days(project, project_dir):
    file = project_dir / "dirigent.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    from dirigent.project import Project

    for days, good in ((30, True), (0, False), ("many", False), (True, False)):
        file.write_text(json.dumps({**data, "lessons": {"valid_days": days}}), encoding="utf-8")
        if good:
            common.set_clock(DAY)
            assert lessons.expiry(Project.load("demo")) == "2027-01-28"
        else:
            with pytest.raises(DirigentError, match="valid_days"):
                lessons.expiry(Project.load("demo"))


def test_di85_k5_rule_hits_the_files_of_the_package_in_the_run(project, project_dir, machine):
    (project_dir / "src").mkdir()
    (project_dir / "src" / "money.py").write_text("x = 1\n", encoding="utf-8")
    (project_dir / "docs" / "backlog.csv").write_text(
        "id;story;criteria;area\nP-001;Total;\"K1 works; error case: text\";src/**,tests/**,calculator.py\n"
        "P-002;Other;\"K1 works; error case: text\";other/**\n", encoding="utf-8")
    git(project_dir, "add", "-A")
    git(project_dir, "commit", "-q", "-m", "Backlog")
    lessons.new(project, "Round money", detect=["path:src/money.py"])
    m = machine()
    first, second = m.packages()
    assert "L-01" in m._knowledge_fetch(first)[0]
    assert m._knowledge_fetch(second)[0] == ""


def test_di85_k6_command_line(project, capsys):
    common.set_clock(DAY)
    assert cli.main(["lesson", "demo", "--new", "Round money", "--detect", "path:src/**", "--expires", "2026-12-30"]) == 0
    assert "L-01 [confirmed] Round money (detect path:src/**; until 2026-12-30)" in capsys.readouterr().out
    cli.main(["lesson", "demo", "--question", "change src/money.py"])
    assert "Round money" in capsys.readouterr().out
    common.set_clock(DAY + dt.timedelta(days=2))
    cli.main(["lesson", "demo"])
    assert "expired since 2026-12-30" in capsys.readouterr().out
    cli.main(["retro", "demo"])
    assert "- L-01: Round money" in capsys.readouterr().out
    cli.main(["lesson", "demo", "--confirm", "L-01"])
    assert "until 2027-06-29" in capsys.readouterr().out
