"""Directory of executors. No executor is a fixed dependency of the
core (DI-09): if one is missing, the preflight check reports it, and a run ends
limited instead of crashing."""

from __future__ import annotations

from typing import Callable

from .agents import ClaudeCode, Codex, OpenCode
from .mock import Mock
from .contract import Assignment, Executor, Result, ProcessBook
from .more import Human, ModelApi, Script, Tool

FACTORIES: dict[str, Callable[[], Executor]] = {
    "claude-code": ClaudeCode,
    "opencode": OpenCode,
    "codex": Codex,
    "model-api": ModelApi,
    "script": Script,
    "tool": Tool,
    "human": Human,
    "mock": Mock,
}


class Directory:
    """Returns executors by name. Tests can register their own."""

    def __init__(self, extra: dict[str, Executor] | None = None):
        self._done: dict[str, Executor] = dict(extra or {})

    def fetch(self, name: str) -> Executor | None:
        if name not in self._done:
            factory = FACTORIES.get(name)
            if factory is None:
                return None
            self._done[name] = factory()
        return self._done[name]

    def available(self, name: str) -> bool:
        executor = self.fetch(name)
        return bool(executor and executor.available()[0])

    def names(self) -> list[str]:
        return sorted(set(FACTORIES) | set(self._done))


__all__ = ["Assignment", "Executor", "Result", "ProcessBook", "Directory", "Mock", "FACTORIES"]
