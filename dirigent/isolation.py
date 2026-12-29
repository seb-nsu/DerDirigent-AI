"""Isolation of unattended runs in a container (DI-37).

A worktree only separates files. Network, keys and the rest of the machine
stay reachable for the executor. That is why the executor and the check command
of an unattended run run in a Docker container when the envelope
asks for it:

    "isolation": {"kind": "docker", "image": "dirigent-executor:1",
                  "net": "bridge", "check_command_net": "none"}

Without isolation an unattended run starts only with a reason:

    "isolation": {"kind": "none", "reasoning": "mock only, no network"}

What the container provides:
- Only the worktree is mounted writable (``/work``), the file system
  of the image is read-only, ``HOME`` lies in a volatile ``/tmp``.
- No capabilities (``--cap-drop=ALL``), no new privileges, limits for
  processes and memory.
- Environment variables go in only by name (``-e NAME``), and only those
  the Dirigent lets through anyway. Values never appear on the command line.
- When the time runs out, the container is removed by name, not only the
  Docker client ended.

Net targets (DI-41): with ``"net_guard": "<name>"`` the executor hangs on an
internal network ``<name>-net`` without a way out; it gets out only through the
proxy container ``<name>``, which lets through only the ``net_targets`` of the envelope
(``net_guard.py``). Set up with ``dirigent net <project>``. Without
a net guard the executor reaches every target with ``bridge``; the preflight check
warns then. Git runs in the container read-only
(on Linux and macOS); the Dirigent makes the commits on the machine.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any, Callable

from .executor.contract import Run, ProcessBook, process_execute
from .common import home

KINDS = ("docker", "none")
# Older envelopes wrote "keine" (and briefly "no"); both mean "none".
NONE_ALIASES = ("none", "no", "keine")
WORK = "/work"
HOME = "/tmp/home"
_IMAGE = re.compile(r"^[a-z0-9][a-z0-9._/:@-]{0,199}$")
_NET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SIZE = re.compile(r"^[0-9]+[kmg]?$")
GUARD_PORT = 3128

# Variables that only make sense on the machine (paths of the machine).
ONLY_CALCULATOR = {
    "PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT",
    "TEMP", "TMP", "TMPDIR", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
}
# What the Docker client itself needs, but does not go into the container.
CLIENT = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "TEMP", "TMP",
          "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY")


def spec_verify(spec: Any) -> list[str]:
    """Errors in the ``isolation`` value of the envelope; empty means valid."""
    if not isinstance(spec, dict):
        return ["envelope without isolation: {\"kind\": \"docker\", \"image\": …} or {\"kind\": \"none\", \"reasoning\": …}"]
    kind = spec.get("kind")
    if kind in NONE_ALIASES:
        kind = "none"
    if kind not in KINDS:
        return [f"isolation.kind must be docker or none, not {kind!r}"]
    if kind == "none":
        reasoning = spec.get("reasoning")
        if not isinstance(reasoning, str) or len(reasoning.strip()) < 10:
            return ["isolation none needs a reasoning (at least 10 characters)"]
        return []
    error = []
    image = spec.get("image")
    if not isinstance(image, str) or not _IMAGE.match(image):
        error.append(f"isolation.image invalid: {image!r}")
    for keys, standard in (("net", "bridge"), ("check_command_net", "none")):
        net = spec.get(keys, standard)
        if not isinstance(net, str) or not _NET.match(net) or net == "host" or net.startswith("container"):
            error.append(f"isolation.{keys} invalid: {net!r} (host and container:… are forbidden)")
    for keys in ("storage",):
        value = spec.get(keys, "4g")
        if not isinstance(value, str) or not _SIZE.match(value):
            error.append(f"isolation.{keys} invalid: {value!r}")
    guard = spec.get("net_guard")
    if guard is not None and (not isinstance(guard, str) or not _NET.match(guard) or len(guard) > 50):
        error.append(f"isolation.net_guard invalid: {guard!r}")
    processes = spec.get("processes", 512)
    if not isinstance(processes, int) or isinstance(processes, bool) or not 16 <= processes <= 65536:
        error.append(f"isolation.processes invalid: {processes!r}")
    return error


def active(spec: dict[str, Any] | None) -> bool:
    return isinstance(spec, dict) and spec.get("kind") == "docker"


def _git_common(folder: Path) -> Path | None:
    """Shared Git folder of a worktree, so that Git can read in the container."""
    pointer = folder / ".git"
    if not pointer.is_file():
        return None
    try:
        text = pointer.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text.startswith("gitdir:"):
        return None
    own = Path(text.split(":", 1)[1].strip())
    if not own.is_absolute():
        own = (folder / own).resolve()
    # <repo>/.git/worktrees/<name>
    if own.parent.name == "worktrees":
        return own.parent.parent
    return None


def command_build(
    spec: dict[str, Any],
    command: list[str],
    folder: Path,
    environment: dict[str, str],
    name: str,
    net: str | None = None,
) -> tuple[list[str], dict[str, str]]:
    """Docker command and environment of the Docker client. Values of the variables
    are only in the environment of the client, never on the command line."""
    guard = spec.get("net_guard")
    proxy: list[str] = []
    if net is None and guard:
        net = guard_net(guard)
        address = f"http://{guard}:{GUARD_PORT}"
        for variable in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
            proxy += ["-e", f"{variable}={address}"]
    docker = [
        "docker", "run", "--rm", "-i", "--name", name,
        "--network", net or spec.get("net", "bridge"),
        *proxy,
        "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--pids-limit", str(spec.get("processes", 512)),
        "--memory", str(spec.get("storage", "4g")),
        "--read-only", "--tmpfs", "/tmp:rw,exec,size=2g",
        "-v", f"{Path(folder).resolve()}:{WORK}", "-w", WORK,
        "-e", f"HOME={HOME}",
    ]
    if sys.platform != "win32" and hasattr(os, "getuid"):
        docker += ["--user", f"{os.getuid()}:{os.getgid()}"]
        common = _git_common(Path(folder))
        if common is not None:
            # Same path as on the machine, so that the reference in .git is right; read-only.
            docker += ["-v", f"{common}:{common}:ro"]
    client = {k: os.environ[k] for k in CLIENT if k in os.environ}
    for keys in sorted(environment):
        if keys in ONLY_CALCULATOR or not _NAME.match(keys):
            continue
        docker += ["-e", keys]
        client[keys] = environment[keys]
    return docker + [str(spec["image"]), *command], client


def execute(
    spec: dict[str, Any] | None,
    command: list[str],
    folder: Path,
    environment: dict[str, str],
    timeout: int,
    book: ProcessBook | None = None,
    specs: dict[str, Any] | None = None,
    input_: str | None = None,
    net: str | None = None,
    watch: Callable[[str], bool] | None = None,
) -> Run:
    """Like ``process_execute``, but in the container when the value asks for it."""
    if not active(spec):
        return process_execute(command, folder, environment, timeout, book, specs, input_, watch)
    name = f"dirigent-{uuid.uuid4().hex[:12]}"
    docker, client = command_build(spec, command, folder, environment, name, net)
    run = process_execute(docker, folder, client, timeout, book,
                              {**(specs or {}), "container": name}, input_, watch)
    if run.aborted or run.code is None:
        remove(name, client)
    return run


def remove(name: str, client: dict[str, str] | None = None) -> None:
    program = shutil.which("docker", path=(client or os.environ).get("PATH"))
    if not program:
        return
    try:
        subprocess.run([program, "rm", "-f", name], env=client or None, capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def ready(spec: dict[str, Any]) -> list[str]:
    """Obstacles before an isolated run: Docker reachable, image present."""
    if not active(spec):
        return []
    program = shutil.which("docker")
    if not program:
        return ["isolation asks for Docker, but docker is not installed"]
    try:
        service = subprocess.run([program, "version", "--format", "{{.Server.Version}}"],
                                capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError) as error:
        return [f"Docker does not answer: {error}"]
    if service.returncode != 0:
        return ["Docker service is not running (docker version without server)"]
    image = subprocess.run([program, "image", "inspect", str(spec["image"])],
                          capture_output=True, text=True, timeout=30, check=False)
    if image.returncode != 0:
        return [f"image {spec['image']} missing; build with: docker build -t {spec['image']} -f docker/Dockerfile ."]
    return []


# --- Net guard (DI-41) -----------------------------------------------------------------


def guard_net(name: str) -> str:
    return f"{name}-net"


def guard_log(name: str) -> Path:
    return home() / "net" / name / "rejected.jsonl"


def _docker(*arguments: str) -> subprocess.CompletedProcess[str] | None:
    program = shutil.which("docker")
    if not program:
        return None
    try:
        return subprocess.run([program, *arguments], capture_output=True, text=True, timeout=120, check=False)
    except (OSError, subprocess.SubprocessError):
        return None


def guard_ready(spec: dict[str, Any]) -> list[str]:
    """Obstacles: internal network missing or the proxy is not running."""
    name = spec.get("net_guard")
    if not active(spec) or not name:
        return []
    net = _docker("network", "inspect", guard_net(name))
    if net is None or net.returncode != 0:
        return [f"network {guard_net(name)} missing; set up with: dirigent net <project>"]
    run = _docker("inspect", "-f", "{{.State.Running}}", name)
    if run is None or run.returncode != 0 or run.stdout.strip() != "true":
        return [f"net guard {name} is not running; set up with: dirigent net <project>"]
    return []


def guard_setup(spec: dict[str, Any], targets: list[str]) -> list[str]:
    """Creates the internal network and restarts the proxy with the net targets of the envelope.
    Returns errors; empty means set up."""
    name = spec.get("net_guard")
    if not active(spec) or not name:
        return ["envelope names no net_guard in isolation"]
    if not targets:
        return ["envelope names no net_targets; without a target the network would stay closed completely"]
    if any(not re.match(r"^(\*\.)?[A-Za-z0-9.-]+(:[0-9]{1,5})?$", z) for z in targets):
        return ["net_targets contain invalid entries (allowed: host, *.domain, host:port)"]
    net = guard_net(name)
    if (_docker("network", "inspect", net) or subprocess.CompletedProcess([], 1)).returncode != 0:
        created = _docker("network", "create", "--internal", net)
        if created is None or created.returncode != 0:
            return [f"network {net} could not be created: {(created.stderr if created else 'docker missing').strip()}"]
    log = guard_log(name)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.touch(exist_ok=True)
    module = Path(__file__).with_name("net_guard.py").resolve()
    _docker("rm", "-f", name)
    command = ["run", "-d", "--name", name, "--restart", "unless-stopped", "--network", "bridge",
              "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--memory", "256m",
              "-v", f"{module}:/net_guard.py:ro", "-v", f"{log.parent.resolve()}:/log"]
    if sys.platform != "win32" and hasattr(os, "getuid"):
        command += ["--user", f"{os.getuid()}:{os.getgid()}"]
    command += [str(spec["image"]), "python3", "/net_guard.py", "--targets", ",".join(targets),
               "--port", str(GUARD_PORT), "--log", "/log/rejected.jsonl"]
    started = _docker(*command)
    if started is None or started.returncode != 0:
        return [f"net guard could not be started: {(started.stderr if started else 'docker missing').strip()}"]
    connected = _docker("network", "connect", net, name)
    if connected is None or connected.returncode != 0:
        return [f"net guard could not be connected to {net}: {(connected.stderr if connected else '').strip()}"]
    return []
