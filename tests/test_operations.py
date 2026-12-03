"""Merge closes nothing (DI-05), GitHub mirror (DI-03), cleanup (DI-20), command line."""

import json

from conftest import script_good, git

from dirigent import cleanup, gitops
from dirigent.cli import main
from dirigent.mirror import Mirror


def test_pr_text_without_closing_keywords(machine):
    m = machine()
    package = m.packages()[0]
    package.story = "Fixes errors, closes #12 and fixes #3"
    text = m.pr_text(package)
    assert "closes #12" not in text and "fixes #3" not in text
    assert "draft" in text


def test_merge_without_acceptance_stays_integrated_and_waits(machine, project):
    m = machine()
    m.run("P-001")
    m.e("pull_request", package="P-001", url="https://example.org/pr/1", draft=True)
    git(project.path, "merge", "-q", "--no-ff", "-m", "Merge", "dirigent/P-001")
    messages = m.observe()
    ps = m.package_state("P-001")
    assert messages and ps["state"] == "integrated" and ps["merged"]
    assert ps["waits"]["reason"] == "merged_without_acceptance"
    assert m.approve("P-001") == "accepted"  # only through your confirmation


class GhMock:
    def __init__(self):
        self.calls = []
        self.number = 0

    def __call__(self, arguments):
        self.calls.append(arguments)
        if arguments[:2] == ["api", "graphql"]:
            return 0, json.dumps({"data": {"user": {"projectV2": {"id": "PRJ", "fields": {"nodes": [
                {"id": "F1", "name": "State", "dataType": "TEXT"},
                {"id": "F2", "name": "Iteration", "dataType": "ITERATION", "configuration": {"iterations": [{"id": "IT1", "title": "Woche 48"}]}},
            ]}}}, "organization": None}}), ""
        if arguments[:2] == ["issue", "create"]:
            self.number += 1
            return 0, f"https://github.com/o/r/issues/{self.number}\n", ""
        if arguments[:2] == ["project", "item-add"]:
            return 0, json.dumps({"id": f"ITEM{self.number}"}), ""
        if arguments[0] == "api" and arguments[1].startswith("repos/"):
            return 0, json.dumps({"id": 1000 + self.number}), ""
        return 0, "", ""


def test_mirror_without_access_running_next(machine, project):
    m = machine()
    result = Mirror(m, "o", 1, "o/r", runner=lambda a: (1, "", "keine Berechtigung")).execute()
    assert result["result"] == "not_executed"
    assert [e for e in project.journal.read() if e["kind"] == "mirror"][-1]["result"] == "not_executed"
    assert m.run("P-001").result == "waits"  # the Dirigent carries on unchanged


def test_mirror_with_slices_and_iteration(machine, project, project_dir):
    backlog = (project_dir / "docs" / "backlog.csv").read_text().splitlines()
    backlog[0] += ";scheiben;iteration"
    backlog[1] += ";Teil A,Teil B;Woche 48"
    (project_dir / "docs" / "backlog.csv").write_text("\n".join(backlog) + "\n")
    gh = GhMock()
    m = machine()
    result = Mirror(m, "o", 1, "o/r", runner=gh).execute()
    assert result["result"] == "executed", result
    iterations = [a for a in gh.calls if "--iteration-id" in a]
    assert len(iterations) == 3  # package and both sub-issues get the same iteration
    assert len([a for a in gh.calls if a[-2:] and "sub_issues" in " ".join(a)]) == 2
    # nothing is read back: no gh call reads fields of items
    assert not any(a[:2] == ["project", "item-list"] for a in gh.calls)
    # a second run creates no new issues
    previously = gh.number
    Mirror(m, "o", 1, "o/r", runner=gh).execute()
    assert gh.number == previously


def test_cleanup(machine, project):
    m = machine()
    m.run("P-001")
    listing = cleanup.listing(m)
    assert len(listing) == 1 and not listing[0]["removable"] and "not contained in main" in listing[0]["reason"]
    git(project.path, "merge", "-q", "--no-ff", "-m", "Merge", "dirigent/P-001")
    listing = cleanup.listing(m)
    assert listing[0]["removable"]
    (m.workdir("P-001") / "unsaved.txt").write_text("x")
    messages = cleanup.remove(m, [listing[0]["folder"]])  # checked anew right before
    assert "not clean" in messages[0]
    (m.workdir("P-001") / "unsaved.txt").unlink()
    messages = cleanup.remove(m, [listing[0]["folder"]])
    assert "removed" in messages[0]
    assert gitops.commit_of(project.path, "dirigent/P-001")  # Branch bleibt


def test_command_line(project, capsys, monkeypatch):
    assert main(["status"]) == 0
    assert "next package: P-001" in capsys.readouterr().out
    assert main(["plan", "demo", "P-001"]) == 0
    output = capsys.readouterr().out
    assert "Nothing was started." in output and "cheap: base value standard, size small, risk low" in output
    assert main(["scope", "demo", "--release", "R1", "--target", "Calculating works", "P-001", "P-002"]) == 0
    assert main(["scope", "demo", "--add", "P-003"]) == 1  # without a reason
    assert main(["scope", "demo", "--add", "P-003", "--reason", "customer wants it"]) == 0
    assert main(["board", "--file", str(project.path / "board.html")]) == 0
    assert "baseline 2, now 3" in (project.path / "board.html").read_text()
    assert main(["report", "demo"]) == 0
    assert "release R1" in capsys.readouterr().out
    assert main(["stop", "demo"]) == 0
    assert main(["run", "demo", "P-001"]) == 2
    assert main(["resume", "demo"]) == 0
    assert main(["retro", "demo", "--new", "at most one round", "--metric", "rounds_per_package", "--limit", "1"]) == 0
    assert main(["state", "demo", "P-001", "shipped"]) == 1  # setzt abgenommen voraus
    assert main(["guard-trial", "demo"]) == 0
    assert main(["idea", "demo", "A calculator for fractions"]) == 0
    assert list((project.path / "docs" / "ideas").glob("*-a-calculator-f-r-br-che.md")) or list((project.path / "docs" / "ideas").glob("*.md"))
