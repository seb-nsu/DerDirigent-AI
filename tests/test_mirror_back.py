"""Read back an approval by click in the GitHub project (DI-03)."""

from __future__ import annotations

import json

import pytest

from conftest import git

from dirigent.common import DirigentError
from dirigent.mirror import mirror_build

FUTURE = "2099-01-01T00:00:00Z"
PAST = "2000-01-01T00:00:00Z"


class Gh:
    """gh with a project that has a field Approval."""

    def __init__(self, account="machine-account"):
        self.account = account
        self.calls = []
        self.number = 0
        self.values = {}  # item -> value in the field Approval

    def click(self, item, login, time=FUTURE, name="approved"):
        self.values[item] = {"name": name, "updatedAt": time, "creator": {"login": login}}

    def __call__(self, a):
        self.calls.append(a)
        if a[:2] == ["api", "user"]:
            return 0, json.dumps({"login": self.account}), ""
        if a[:2] == ["api", "graphql"]:
            if any("fieldValueByName" in x for x in a):
                item = next(x.split("=", 1)[1] for x in a if x.startswith("item="))
                return 0, json.dumps({"data": {"node": {"fieldValueByName": self.values.get(item)}}}), ""
            return 0, json.dumps({"data": {"user": {"projectV2": {"id": "PRJ", "fields": {"nodes": [
                {"id": "F1", "name": "State", "dataType": "TEXT"},
                {"id": "F9", "name": "Approval", "dataType": "SINGLE_SELECT", "options": [{"id": "O1", "name": "approved"}]},
            ]}}}, "organization": None}}), ""
        if a[:2] == ["issue", "create"]:
            self.number += 1
            return 0, f"https://github.com/o/r/issues/{self.number}\n", ""
        if a[:2] == ["project", "item-add"]:
            return 0, json.dumps({"id": f"ITEM{self.number}"}), ""
        if a[:2] == ["project", "item-edit"] and "--clear" in a:
            self.values.pop(a[a.index("--id") + 1], None)
        return 0, "", ""


def configure(folder, **mirror):
    file = folder / "dirigent.json"
    data = json.loads(file.read_text())
    data["mirror"] = {"owner": "o", "number": 1, "repo": "o/r", **mirror}
    file.write_text(json.dumps(data))
    git(folder, "commit", "-qam", "Spiegel einstellen")


def prepare(machine, project_dir, **mirror):
    configure(project_dir, **mirror)
    gh = Gh()
    m = machine()
    assert m.run("P-001").result == "waits"
    sp = mirror_build(m, runner=gh)
    sp.execute()
    item = json.loads(sp.mapping_path.read_text())["P-001"]["item"]
    return m, sp, gh, item


def test_off_without_setting(machine, project_dir):
    m, sp, gh, item = prepare(machine, project_dir)
    gh.click(item, "user")
    assert sp.read_back()["result"] == "off"
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"


def test_click_gives_free_and_becomes_cleared(machine, project_dir, project):
    m, sp, gh, item = prepare(machine, project_dir, read_back=True, approvers=["User"])
    gh.click(item, "user")
    result = sp.read_back()
    assert result["approved"] == ["P-001"], result
    assert m.package_state("P-001")["state"] == "accepted"
    approval = [e for e in project.journal.read() if e["kind"] == "approval"][-1]
    assert approval["origin"] == {"source": "github_project", "login": "user", "time": FUTURE}
    assert item not in gh.values  # a click counts only once
    assert sp.read_back()["approved"] == []


@pytest.mark.parametrize("login,time,expected", [
    ("machine-account", FUTURE, "gh account of this machine"),
    ("foreign", FUTURE, "not in mirror.approvers"),
    ("user", PAST, "older than the hold"),
])
def test_click_becomes_refused(machine, project_dir, login, time, expected):
    m, sp, gh, item = prepare(machine, project_dir, read_back=True, approvers=["user", "machine-account"])
    gh.click(item, login, time)
    result = sp.read_back()
    assert result["approved"] == [] and expected in result["refused"][0]["reason"]
    assert m.package_state("P-001")["waits"]["reason"] == "acceptance_confirm"
    assert item not in gh.values


def test_merge_is_per_click_not_to_approve(machine, project_dir):
    m, sp, gh, item = prepare(machine, project_dir, read_back=True, approvers=["user"])
    m.approve("P-001")
    assert m.run("P-001").result == "waits"
    gh.click(item, "user")
    result = sp.read_back()
    assert "merge" in result["refused"][0]["reason"]


def test_without_approver_list_becomes_nothing_read(machine, project_dir):
    m, sp, gh, item = prepare(machine, project_dir, read_back=True)
    with pytest.raises(DirigentError):
        sp.read_back()
