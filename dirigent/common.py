"""Small building blocks every module needs: clock, files, locks, path patterns."""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import secrets
import sys
import threading
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator


class DirigentError(Exception):
    """Errors the Dirigent shows you as a message, not as a crash."""


# --- Uhr -------------------------------------------------------------------

_fixed_time: _dt.datetime | None = None


def now() -> _dt.datetime:
    """Current time in UTC. Tests can fix it with ``set_clock``."""
    if _fixed_time is not None:
        return _fixed_time
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)


def set_clock(time: _dt.datetime | None) -> None:
    global _fixed_time
    _fixed_time = time


def time_text(time: _dt.datetime | None = None) -> str:
    return (time or now()).isoformat().replace("+00:00", "Z")


def time_read(text: str) -> _dt.datetime:
    return _dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


# --- Storage outside the repositories ---------------------------------------


def home() -> Path:
    """Folder of the Dirigent outside every repository.

    Stop files, imprint, budget, approval envelopes and work folders live here,
    so everything no executor may write (DI-11, DI-13, DI-07).
    """
    path = os.environ.get("DIRIGENT_HOME")
    base = Path(path) if path else Path.home() / ".dirigent"
    base.mkdir(parents=True, exist_ok=True)
    from .migrate import home_folder

    home_folder(base)
    return base


# --- Files ------------------------------------------------------------------


def json_read(path: Path, standard: Any = None) -> Any:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return standard
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise DirigentError(f"{path} is not valid JSON: {error}") from error


def json_write(path: Path, data: Any) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    text_write(path, text)


def text_write(path: Path, text: str) -> None:
    """Writes atomically: first a sibling file, then rename."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Unique per process and thread: parallel roles write from one process.
    between = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.{secrets.token_hex(4)}.new")
    between.write_text(text, encoding="utf-8", newline="\n")
    os.replace(between, path)


def canonical(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def hash_text(text: str | bytes) -> str:
    if isinstance(text, str):
        text = text.encode("utf-8")
    return hashlib.sha256(text).hexdigest()


def hash_file(path: Path) -> str | None:
    try:
        return hash_text(Path(path).read_bytes())
    except FileNotFoundError:
        return None


# --- Processes --------------------------------------------------------------


def process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":  # pragma: no cover - only on Windows
        import ctypes

        process = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not process:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(process, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(process)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # zombie processes count as finished
        with open(f"/proc/{pid}/stat", encoding="ascii") as file:
            return file.read().split()[2] != "Z"
    except OSError:
        return True


# --- Locks ------------------------------------------------------------------


_THREAD_BLOCK: dict[str, threading.Lock] = {}
_THREAD_BLOCK_PROTECTION = threading.Lock()


def _thread_lock(path: Path) -> threading.Lock:
    keys = os.path.normcase(str(path.resolve()))
    with _THREAD_BLOCK_PROTECTION:
        return _THREAD_BLOCK.setdefault(keys, threading.Lock())


@contextmanager
def lock(path: Path, wait: float = 30.0) -> Iterator[None]:
    """Simple file lock that works the same on all systems.

    A lock whose process is no longer alive is taken over. Threads of the same
    process wait for each other first, so that on Windows none ever deletes the file
    while another reads it.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    thread = _thread_lock(path)
    get = thread.acquire(timeout=wait) if wait > 0 else thread.acquire(blocking=False)
    if not get:
        raise DirigentError(f"lock {path} is held in this process")
    try:
        end = time.monotonic() + wait
        while True:
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                break
            except (FileExistsError, PermissionError):
                # PermissionError: on Windows the file is being deleted right now.
                try:
                    holder = int(path.read_text() or "0")
                except (OSError, ValueError):
                    holder = 0
                if holder and not process_alive(holder):
                    try:
                        path.unlink(missing_ok=True)
                    except PermissionError:
                        pass
                    continue
                if time.monotonic() > end:
                    raise DirigentError(f"lock {path} is held by process {holder}")
                time.sleep(0.05)
        try:
            yield
        finally:
            for _ in range(50):
                try:
                    path.unlink(missing_ok=True)
                    break
                except PermissionError:  # Windows: another process is reading right now
                    time.sleep(0.02)
    finally:
        thread.release()


# --- Path patterns ----------------------------------------------------------


@lru_cache(maxsize=512)
def _pattern_regex(pattern: str) -> re.Pattern[str]:
    parts: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            parts.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            parts.append(".*")
            i += 2
        elif pattern[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(parts) + "$")


def path_normal(path: str) -> str:
    path = path.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def fits(path: str, pattern: str | list[str]) -> bool:
    """Checks a relative path against patterns with ``*``, ``?`` and ``**``.

    A pattern ending in ``/`` stands for the whole folder.
    """
    if isinstance(pattern, (list, tuple)):
        return any(fits(path, m) for m in pattern)
    path = path_normal(path)
    pattern = path_normal(pattern)
    if pattern.endswith("/"):
        pattern += "**"
    return bool(_pattern_regex(pattern).match(path))
