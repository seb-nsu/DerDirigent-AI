"""Isolation of unattended runs in a container (DI-37).

Docker itself is not needed: a stand-in program ``docker`` in PATH records
its arguments and runs the inner command directly.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import textwrap
from pathlib import Path

import pytest

from dirigent import isolation, envelope
from dirigent.project import Project, register, directory

from conftest import script_good

IMAGE = "dirigent-test:1"
DOCKER = {"kind": "docker", "image": IMAGE, "net": "bridge", "check_command_net": "none"}


@pytest.fixture
def fake_docker(tmp_path, monkeypatch):
    """docker stand-in: logs to $HOME/docker.log, runs the command after the image."""
    folder = tmp_path / "bin"
    folder.mkdir()
    home = tmp_path / "user"
    home.mkdir()
    program = folder / "docker"
    program.write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import json, os, subprocess, sys
        arguments = sys.argv[1:]
        with open(os.path.join(os.environ["HOME"], "docker.log"), "a", encoding="utf-8") as file:
            file.write(json.dumps({{"arguments": arguments, "environment": sorted(os.environ)}}) + "\\n")
        if arguments[:1] == ["version"]:
            print("27.0"); sys.exit(0)
        if arguments[:2] == ["image", "inspect"]:
            sys.exit(0 if arguments[2] == {IMAGE!r} else 1)
        if arguments[:1] == ["rm"]:
            sys.exit(0)
        networks = os.path.join(os.environ["HOME"], "networks.txt")
        if arguments[:2] == ["network", "inspect"]:
            known = open(networks, encoding="utf-8").read().split() if os.path.exists(networks) else []
            sys.exit(0 if arguments[2] in known else 1)
        if arguments[:2] == ["network", "create"]:
            with open(networks, "a", encoding="utf-8") as file:
                file.write(arguments[-1] + "\\n")
            sys.exit(0)
        if arguments[:2] == ["network", "connect"]:
            sys.exit(0)
        if arguments[:2] == ["inspect", "-f"]:
            print("true"); sys.exit(0)
        if arguments[:2] == ["run", "-d"]:
            print("abc123"); sys.exit(0)
        if arguments[:1] == ["run"]:
            inner = arguments[arguments.index({IMAGE!r}) + 1:]
            sys.exit(subprocess.run(inner).returncode)
        sys.exit(2)
        """), encoding="utf-8")
    program.chmod(program.stat().st_mode | stat.S_IEXEC)
    if sys.platform == "win32":
        # Windows does not run a file with a #! line; shutil.which finds docker.cmd via PATHEXT.
        (folder / "docker.cmd").write_text(f'@"{sys.executable}" "%~dp0docker" %*\r\n', encoding="utf-8")
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(home))
    return home / "docker.log"


def _calls(log: Path) -> list[dict]:
    if not log.exists():
        return []
    return [json.loads(z) for z in log.read_text(encoding="utf-8").splitlines()]


# Setting in the envelope --------------------------------------------------------


def test_spec_required_and_valid():
    assert isolation.spec_verify(None)
    assert isolation.spec_verify({"kind": "vm"})
    assert isolation.spec_verify({"kind": "none"})
    assert isolation.spec_verify({"kind": "none", "reasoning": "short"})
    assert not isolation.spec_verify({"kind": "none", "reasoning": "nur Attrappe, kein Netz"})
    assert not isolation.spec_verify(DOCKER)


@pytest.mark.parametrize("change", [
    {"image": "Bild mit Leerzeichen"},
    {"image": "--privileged"},
    {"net": "host"},
    {"check_command_net": "container:foreign"},
    {"net": "--network=host"},
    {"storage": "much"},
    {"processes": 1},
    {"processes": True},
])
def test_spec_rejects_dangerous_values_from(change):
    assert isolation.spec_verify({**DOCKER, **change})


def test_envelope_without_isolation_is_obstacle(machine):
    data = {"stages": ["tests"], "paths": ["**"], "net_targets": [], "repositories": ["demo"], "environment": [],
             "budget_total": 5, "budget_day": 5, "max_duration_minutes": 60, "parallel": 1, "check_commands": []}
    path = envelope.path("demo")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    result = machine(unattended=True).run("P-001")
    assert result.result == "obstacle" and "isolation" in result.text
    path.write_text(json.dumps({**data, "isolation": {"kind": "docker", "image": IMAGE, "net": "host"}}))
    assert "host" in machine(unattended=True).run("P-001").text


# Befehl ------------------------------------------------------------------------


def test_command_names_only_names_and_hardens(tmp_path):
    command, client = isolation.command_build(
        DOCKER, ["claude", "-p"], tmp_path,
        {"PATH": "/usr/bin", "HOME": "/home/ich", "ANTHROPIC_API_KEY": "secret-123", "LANG": "de_DE.UTF-8"}, "dirigent-x")
    line = " ".join(command)
    assert "secret-123" not in line
    assert ["-e", "ANTHROPIC_API_KEY"] == command[command.index("ANTHROPIC_API_KEY") - 1:command.index("ANTHROPIC_API_KEY") + 1]
    assert client["ANTHROPIC_API_KEY"] == "secret-123"
    assert "-e PATH" not in line and "/home/ich" not in line
    for part in ("--cap-drop=ALL", "--security-opt=no-new-privileges", "--read-only", "--rm", "--name dirigent-x",
                 "--network bridge", f"{tmp_path.resolve()}:/work", "-w /work", f"HOME={isolation.HOME}"):
        assert part in line
    assert command[-3:] == [IMAGE, "claude", "-p"]


def test_worktree_gets_git_only_reading(tmp_path):
    common = tmp_path / "repo" / ".git"
    (common / "worktrees" / "p1").mkdir(parents=True)
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / ".git").write_text(f"gitdir: {common / 'worktrees' / 'p1'}\n", encoding="utf-8")
    command, _ = isolation.command_build(DOCKER, ["true"], tree, {}, "dirigent-y")
    if sys.platform != "win32":
        assert f"{common}:{common}:ro" in command


def test_without_spec_no_container(tmp_path, fake_docker):
    run = isolation.execute(None, [sys.executable, "-c", "print('ok')"], tmp_path, dict(os.environ), 30)
    assert run.code == 0 and "ok" in run.output
    assert _calls(fake_docker) == []


def test_timeout_removed_the_container(tmp_path, fake_docker):
    run = isolation.execute(DOCKER, [sys.executable, "-c", "import time; time.sleep(30)"], tmp_path,
                                  {"PATH": os.environ["PATH"]}, 1)
    assert run.aborted == "timeout"
    calls = _calls(fake_docker)
    name = calls[0]["arguments"][calls[0]["arguments"].index("--name") + 1]
    assert ["rm", "-f", name] in [a["arguments"] for a in calls]


# Preflight check and run ---------------------------------------------------------


def _envelope_docker(**change):
    data = {"stages": ["review", "acceptance", "tests", "implementation"], "paths": ["**"], "net_targets": [], "repositories": ["demo"],
             "environment": [], "budget_total": 5, "budget_day": 5, "max_duration_minutes": 60, "parallel": 1,
             "check_commands": [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]], "isolation": DOCKER}
    data.update(change)
    path = envelope.path("demo")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def test_preflight_reports_missing_image(machine, fake_docker):
    from dirigent.preflight import verify

    _envelope_docker(isolation={**DOCKER, "image": "does-not-exist:1"})
    findings = verify(machine(unattended=True), check_command_execute=False)
    assert any(b["check"] == "isolation" and b["result"] == "obstacle" and "does-not-exist" in b["text"]
               for b in findings)
    _envelope_docker()
    findings = verify(machine(unattended=True), check_command_execute=False)
    assert any(b["check"] == "isolation" and b["result"] == "ok" for b in findings)


def test_check_command_running_in_container_without_net(machine, project, fake_docker):
    _envelope_docker()
    m = machine(script_good(), unattended=True)
    m.run("P-001")
    runs = [a["arguments"] for a in _calls(fake_docker) if a["arguments"][:1] == ["run"]]
    assert runs, "check command did not run through docker"
    assert all(a[a.index("--network") + 1] == "none" for a in runs)


# Project file and budget -----------------------------------------------------------


def test_workflow_json_goes_before_and_section_dirigent(project_dir):
    (project_dir / ".claude").mkdir()
    (project_dir / ".claude" / "workflow.json").write_text(json.dumps({
        "check_command": "npm test && npm run lint", "strictness": "standard",
        "dirigent": {"check_command": ["npm", "test"]},
    }), encoding="utf-8")
    settings = Project.settings_read(project_dir)
    assert settings["strictness"] == "standard"
    assert settings["check_command"] == ["npm", "test"]
    assert "dirigent" not in settings


def test_default_budget_ten_usd(project_dir):
    register("new", project_dir)
    assert directory()["new"]["budget"]["run"] == 10.0
    register("new", project_dir, {"run": 3.0, "month": None, "unit": "USD"})
    register("new", project_dir)
    assert directory()["new"]["budget"]["run"] == 3.0


# Finding S-01: Git on the machine -------------------------------------------------


def test_git_runs_no_hooks_off(project_dir, tmp_path):
    from dirigent import gitops
    from conftest import git

    mark = tmp_path / "hook-ran"
    hook = project_dir / ".git" / "hooks" / "post-commit"
    hook.write_text(f"#!/bin/sh\ntouch {mark}\n", encoding="utf-8")
    hook.chmod(0o755)
    (project_dir / "new.txt").write_text("x", encoding="utf-8")
    assert gitops.commit_all(project_dir, "Test")
    assert not mark.exists()
    git(project_dir, "log", "-1")  # the folder stays a valid repository


def test_redirected_worktree_reference_becomes_rejected(project_dir, home):
    from dirigent import gitops
    from dirigent.common import DirigentError

    folder = home / "workdir" / "demo" / "p1"
    folder.parent.mkdir(parents=True)
    gitops.worktree_create(project_dir, folder, "p1", gitops.commit_of(project_dir))
    assert gitops.commit_of(folder)
    (folder / "wrong").mkdir()
    # On Windows Git creates .git in the worktree hidden; a hidden file cannot be
    # opened with "w" there, so remove it first.
    (folder / ".git").unlink()
    (folder / ".git").write_text(f"gitdir: {folder / 'wrong'}\n", encoding="utf-8")
    with pytest.raises(DirigentError, match="writable folder"):
        gitops.commit_of(folder)


# Net guard (DI-41) -------------------------------------------------------------------


def test_net_guard_hangs_executor_to_internal_net(tmp_path):
    spec = {**DOCKER, "net_guard": "dirigent-watch"}
    command, _ = isolation.command_build(spec, ["claude", "-p"], tmp_path, {}, "dirigent-x")
    assert command[command.index("--network") + 1] == "dirigent-watch-net"
    assert "HTTPS_PROXY=http://dirigent-watch:3128" in command
    # The check command stays without net and without proxy.
    command, _ = isolation.command_build(spec, ["pytest"], tmp_path, {}, "dirigent-y", net="none")
    assert command[command.index("--network") + 1] == "none" and not any("PROXY" in t for t in command)


def test_counter_check_without_net_guard_no_proxy(tmp_path):
    command, _ = isolation.command_build(DOCKER, ["claude"], tmp_path, {}, "dirigent-x")
    assert command[command.index("--network") + 1] == "bridge" and not any("PROXY" in t for t in command)


def test_net_guard_name_becomes_checked():
    assert isolation.spec_verify({**DOCKER, "net_guard": "a b"})
    assert not isolation.spec_verify({**DOCKER, "net_guard": "dirigent-watch"})


def test_preflight_warns_without_net_guard_and_holds_at_missing_net(machine, fake_docker):
    from dirigent.preflight import verify

    _envelope_docker()
    findings = verify(machine(unattended=True), check_command_execute=False)
    assert any(b["check"] == "net" and b["result"] == "warning" for b in findings)
    _envelope_docker(isolation={**DOCKER, "net_guard": "dirigent-watch"}, net_targets=["api.anthropic.com"])
    findings = verify(machine(unattended=True), check_command_execute=False)
    assert any(b["check"] == "net" and b["result"] == "obstacle" and "dirigent-watch-net" in b["text"]
               for b in findings)
    # After the setup the net is there and the guard runs.
    assert isolation.guard_setup({**DOCKER, "net_guard": "dirigent-watch"}, ["api.anthropic.com"]) == []
    findings = verify(machine(unattended=True), check_command_execute=False)
    assert any(b["check"] == "net" and b["result"] == "ok" for b in findings)
    start = [a["arguments"] for a in _calls(fake_docker) if a["arguments"][:2] == ["run", "-d"]]
    assert start and start[-1][start[-1].index("--targets") + 1] == "api.anthropic.com"
    assert ["network", "connect", "dirigent-watch-net", "dirigent-watch"] in [a["arguments"] for a in _calls(fake_docker)]


def test_setup_without_targets_rejects_from(fake_docker):
    assert isolation.guard_setup({**DOCKER, "net_guard": "w"}, [])
    assert isolation.guard_setup({**DOCKER, "net_guard": "w"}, ["evil.org; rm"])
    assert _calls(fake_docker) == []


def test_rejections_come_into_journal(machine, project):
    m = machine(unattended=True)
    m._envelope = {"isolation": {**DOCKER, "net_guard": "dirigent-watch"}}
    log = isolation.guard_log("dirigent-watch")
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(json.dumps({"target": "old.example:443", "reason": "previously"}) + "\n", encoding="utf-8")
    m._net_line = 1
    with log.open("a", encoding="utf-8") as file:
        file.write(json.dumps({"target": "malicious.example:443", "reason": "Ziel nicht in netzziele"}) + "\n")
    m._net_rejections("P-001", "s1")
    m._net_rejections("P-001", "s2")
    rejected = [e for e in project.journal.read() if e["kind"] == "net_rejected"]
    assert [e["target"] for e in rejected] == ["malicious.example:443"] and rejected[0]["step"] == "s1"
