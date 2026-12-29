"""Contract of the executors: assignment in, result with evidence out.

Every executor gets the same and delivers the same, whether Claude Code, another
program, a model via API or you. Capabilities are declared;
what is not declared counts as not supported (DI-09).
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..common import json_read, json_write, process_alive

CAPABILITIES = ("write", "resume", "halt", "cost_signal", "model_signal", "command_log")
STATUS = ("ok", "error", "limited", "waits", "aborted", "usage_limit", "loop")

# Environment variables every program needs to start. Keys do not
# belong here; the catalog entry names them.
BASE_ENVIRONMENT = (
    "PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT",
    "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy",
)


@dataclass
class Assignment:
    step: str
    project: str
    package: str
    stage: str
    role: str
    text: str
    workdir: Path
    note_path: Path
    write_area: list[str]
    tier: str
    model: str | None = None
    provider: str | None = None
    think: bool = False
    budget: float | None = None
    timeout: int = 3600
    environment: dict[str, str] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)  # for read-only models: path -> content
    prices: dict[str, Any] | None = None
    # Read-only role that may run commands (acceptance through the user path).
    # The Dirigent discards all changes in the work folder afterwards.
    commands_allowed: bool = False
    # Setting from the envelope (DI-37): {"kind": "docker", ...} runs in the container.
    isolation: dict[str, Any] | None = None
    # Capability net (DI-54): web tools free; mcp_config is the .mcp.json of the main branch,
    # mcp_server its server names. So far only Claude Code supports this.
    net: bool = False
    mcp_config: Path | None = None
    mcp_server: list[str] = field(default_factory=list)
    # Loop guard (DI-82): limit (0: off) and fingerprints of this role's earlier calls.
    loop_limit: int = 0
    loop_earlier: list[Any] = field(default_factory=list)

    @property
    def writing(self) -> bool:
        return bool(self.write_area)


@dataclass
class Result:
    status: str
    text: str = ""
    notes: Path | None = None
    cost: dict[str, Any] | None = None  # {"amount": 0.12, "unit": "USD", "estimated": bool}
    # {"input": n, "output": n}; optionally cache_read and cache_write as part of input (DI-43)
    quantities: dict[str, int] | None = None
    reported: dict[str, Any] | None = None  # {"programm", "version", "modell"}
    commands: list[str] | None = None  # None means: no command log
    tools: list[str] = field(default_factory=list)
    reason: str = ""
    session: str | None = None
    duration: float = 0.0
    calls: list[Any] | None = None  # fingerprints of the calls for the loop guard (DI-82)
    until: str | None = None  # with status usage_limit: reported reset, None if unknown

    def note_text(self) -> str:
        if self.notes and Path(self.notes).exists():
            try:
                return Path(self.notes).read_text(encoding="utf-8", errors="replace")
            except OSError:
                return self.text
        return self.text


class Executor:
    """Base class. An executor is anything that fulfils the contract."""

    name = "base"
    kind = "agent"  # agent, model, tool, human, script, mock
    program: str | None = None

    def capabilities(self) -> dict[str, tuple[bool, str]]:
        return {f: (False, "not declared") for f in CAPABILITIES}

    def can(self, capability: str) -> bool:
        return self.capabilities().get(capability, (False, ""))[0]

    def available(self) -> tuple[bool, str]:
        if self.program and not shutil.which(self.program):
            return False, f"program {self.program!r} not found"
        return True, ""

    def version(self) -> str | None:
        if not self.program or not shutil.which(self.program):
            return None
        try:
            output = subprocess.run(
                [shutil.which(self.program) or self.program, "--version"],
                capture_output=True, text=True, timeout=20,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return (output.stdout or output.stderr).strip().splitlines()[0] if (output.stdout or output.stderr).strip() else None

    def execute(self, assignment: Assignment, book: "ProcessBook | None" = None) -> Result:
        raise NotImplementedError


# --- Processes --------------------------------------------------------------


class ProcessBook:
    """List of a project's running executor processes in the Dirigent's
    folder. ``dirigent stop`` halts them through it (DI-11)."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    def enter(self, pid: int, specs: dict[str, Any]) -> None:
        json_write(self.folder / f"{pid}.json", {"pid": pid, **specs})

    def unregister(self, pid: int) -> None:
        (self.folder / f"{pid}.json").unlink(missing_ok=True)

    def running(self) -> list[dict[str, Any]]:
        entries = []
        for file in sorted(self.folder.glob("*.json")):
            entry = json_read(file, {}) or {}
            if entry.get("pid") and process_alive(int(entry["pid"])):
                entries.append(entry)
            else:
                file.unlink(missing_ok=True)
        return entries


def halt(pid: int, wait: float = 10.0) -> bool:
    """Halts a process with its group. True only once the end was observed."""
    if not process_alive(pid):
        return True
    try:
        if sys.platform == "win32":  # pragma: no cover
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            try:
                os.killpg(pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if not process_alive(pid):
            return True
        time.sleep(0.1)
    if sys.platform != "win32":
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        time.sleep(0.3)
    return not process_alive(pid)


def environment_build(allowed: list[str], extra: dict[str, str] | None = None) -> dict[str, str]:
    environment = {k: v for k, v in os.environ.items() if k in BASE_ENVIRONMENT}
    for name in allowed:
        if name in os.environ:
            environment[name] = os.environ[name]
    environment.update(extra or {})
    return environment


@dataclass
class Run:
    code: int | None
    output: str
    error: str
    aborted: str | None
    duration: float


def process_execute(
    command: list[str],
    folder: Path,
    environment: dict[str, str],
    timeout: int,
    book: ProcessBook | None = None,
    specs: dict[str, Any] | None = None,
    input_: str | None = None,
    watch: Callable[[str], bool] | None = None,
) -> Run:
    """Starts a program without a shell, records it in the process book and ends
    it safely after success, error or timeout (DI-14). ``watch`` sees every line of the
    output while the program runs; if it returns True, the program is ended (DI-82)."""
    program = shutil.which(command[0], path=environment.get("PATH")) or command[0]
    begin = time.monotonic()
    options: dict[str, Any] = {}
    if sys.platform == "win32":  # pragma: no cover
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    try:
        process = subprocess.Popen(
            [program, *command[1:]],
            cwd=folder,
            env=environment,
            stdin=subprocess.PIPE if input_ is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **options,
        )
    except OSError as error:
        return Run(None, "", str(error), "start_failed", 0.0)
    if book:
        book.enter(process.pid, {"command": command[0], "workdir": str(folder), **(specs or {})})
    aborted = None
    try:
        if watch is None:
            output, error = process.communicate(input_, timeout=timeout)
        else:
            output, error, aborted = _watched(process, input_, timeout, watch)
    except subprocess.TimeoutExpired:
        aborted = "timeout"
        halt(process.pid, wait=5)
        output, error = process.communicate()
    finally:
        if process.poll() is None:
            halt(process.pid, wait=5)
        if book:
            book.unregister(process.pid)
    if aborted is None and process.returncode is not None and process.returncode < 0:
        aborted = "halted"
    return Run(process.returncode, output or "", error or "", aborted, time.monotonic() - begin)


def _watched(process: subprocess.Popen, input_: str | None, timeout: int,
             watch: Callable[[str], bool]) -> tuple[str, str, str | None]:
    """Like ``communicate``, but every output line goes to ``watch`` right away."""
    output: list[str] = []
    error: list[str] = []
    hit = threading.Event()

    def read_output() -> None:
        for line in process.stdout:  # type: ignore[union-attr]
            output.append(line)
            if not hit.is_set() and watch(line):
                hit.set()

    def write_input() -> None:
        try:
            process.stdin.write(input_)  # type: ignore[union-attr, arg-type]
            process.stdin.close()  # type: ignore[union-attr]
        except (OSError, ValueError):
            pass  # the program ended without reading everything

    threads = [threading.Thread(target=read_output, daemon=True),
               threading.Thread(target=lambda: error.extend(process.stderr), daemon=True)]  # type: ignore[arg-type]
    if input_ is not None:
        threads.append(threading.Thread(target=write_input, daemon=True))
    for thread in threads:
        thread.start()
    aborted = None
    end = time.monotonic() + timeout
    # As with communicate, the step lasts until the output is closed.
    while threads[0].is_alive() or process.poll() is None:
        if hit.is_set():
            aborted = "loop"
        elif time.monotonic() >= end:
            aborted = "timeout"
        if aborted:
            halt(process.pid, wait=5)
            break
        threads[0].join(0.1)
        if not threads[0].is_alive():
            hit.wait(0.05)  # do not spin while the process is still ending
    for thread in threads:
        thread.join(5)
    if hit.is_set():
        aborted = "loop"
    process.poll()
    return "".join(output), "".join(error), aborted


def cost_from_quantities(quantities: dict[str, int] | None, prices: dict[str, Any] | None) -> dict[str, Any] | None:
    """Computes cost from quantities and catalog prices; marked as an estimate."""
    if not quantities or not prices:
        return None
    amount = amount_from_quantities(quantities, prices)
    if amount is None:
        return None
    return {"amount": round(amount, 6), "unit": prices.get("unit", "USD"), "estimated": True}


def amount_from_quantities(quantities: dict[str, int], prices: dict[str, Any]) -> float | None:
    """Amount from quantities and prices. If the catalog names prices for the cache
    (``cache_read``, ``cache_write``), they apply to those parts of the
    input; otherwise the whole input counts at the input price (DI-43)."""
    try:
        per = float(prices.get("per", 1_000_000))
        input_price = float(prices["input"])
        input_ = quantities.get("input", 0)
        amount = quantities.get("output", 0) * float(prices["output"])
        for kind in ("cache_read", "cache_write"):
            if prices.get(kind) is not None and quantities.get(kind):
                share = min(int(quantities[kind]), input_)
                amount += share * float(prices[kind])
                input_ -= share
        amount += input_ * input_price
    except (KeyError, TypeError, ValueError):
        return None
    return amount / per
