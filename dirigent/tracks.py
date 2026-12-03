"""Tracks for refactoring and performance (DI-62).

Two kinds of work need different evidence than a new function. The
package names its track in the backlog column ``track``:

- ``refactor``: the observable behavior stays the same. The stage ``tests``
  writes characterization tests that are already green on the old state.
  The evidence gate checks both in code: check command green at the commit of the tests,
  and no later step changed one of these test files. Unlike changed
  tests elsewhere, this cannot be approved: a wanted change of
  behavior is a package of its own.
- ``performance``: measure the same way before and after. The ``measure_command`` from the
  project file runs on the base state and on the state of the package, once each
  to warm up and then ``runs`` times. The code takes the last number
  of the output, computes median and range and lets the package through only when
  the improvement is larger than the larger of the two ranges.

Idea and wording of the rules from the Claude Workflow Plugin (MIT,
``skills/team-entwicklung/referenz/wege.md``), here as code.
"""

from __future__ import annotations

import re
import statistics
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import isolation as isolation_mod
from . import gitops, redact
from .executor.contract import environment_build
from .common import DirigentError
from .project import check_command_read

STANDARD_RUNS = 5
_NUMERIC = re.compile(r"[-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?")


@dataclass
class Measurement:
    values: list[float] = field(default_factory=list)
    commit: str | None = None

    @property
    def median(self) -> float:
        return statistics.median(self.values)

    @property
    def spread(self) -> float:
        return max(self.values) - min(self.values)

    def text(self) -> str:
        return (f"median {self.median:g}, smallest {min(self.values):g}, largest {max(self.values):g} "
                f"({len(self.values)} runs, commit {(self.commit or '?')[:12]})")



def numeric(output: str) -> float:
    """The last number of the output is the measured value."""
    hits = _NUMERIC.findall(output or "")
    if not hits:
        raise DirigentError("measure command printed no number")
    return float(hits[-1].replace(",", "."))


def _with_snapshot(repo: Path, commit: str, work: Callable[[Path], Any]) -> Any:
    """Runs ``work`` in a throwaway working folder on ``commit`` and removes it afterwards."""
    with tempfile.TemporaryDirectory(prefix="dirigent-snapshot-") as tmp:
        folder = Path(tmp) / "snapshot"
        gitops.git(repo, "worktree", "add", "--detach", str(folder), commit)
        try:
            return work(folder)
        finally:
            gitops.git(repo, "worktree", "remove", "--force", str(folder), verify=False)


def _execute(command: list[str], folder: Path, timeout: int, isolation: dict[str, Any] | None) -> tuple[bool, str]:
    run = isolation_mod.execute(isolation, command, folder, environment_build([], {"PYTHONDONTWRITEBYTECODE": "1"}),
                                      timeout, net=(isolation or {}).get("check_command_net", "none"))
    output = redact.text(run.output + ("\n" if run.output and run.error else "") + run.error)
    return run.code == 0 and not run.aborted, output


def measure(command: list[str], folder: Path, runs: int, timeout: int, isolation: dict[str, Any] | None = None) -> Measurement:
    measurement = Measurement(commit=gitops.commit_of(folder))
    for number in range(runs + 1):
        ok, output = _execute(command, folder, timeout, isolation)
        if not ok:
            raise DirigentError(f"measure command failed: {output[-300:]}")
        if number:  # the first run only warms up
            measurement.values.append(numeric(output))
    return measurement


@dataclass
class TrackResult:
    passed: bool = True
    reasons: list[str] = field(default_factory=list)
    evidence_items: list[dict[str, Any]] = field(default_factory=list)
    approval_possible: bool = True


def refactor_verify(repo: Path, folder: Path, tests_commit: str | None, test_files: list[str], check_command: list[str],
                  timeout: int, isolation: dict[str, Any] | None = None,
                  earlier: dict[str, bool] | None = None) -> TrackResult:
    """Characterization tests green on the old state and unchanged afterwards. ``earlier`` remembers
    results per commit, so that the check command runs only once at the commit of the tests."""
    result = TrackResult(approval_possible=False)
    if not tests_commit or not test_files:
        result.passed = False
        result.reasons.append("refactor without characterization tests: the stage tests recorded nothing")
        return result
    green = (earlier or {}).get(tests_commit)
    if green is None:
        green, _ = _with_snapshot(repo, tests_commit, lambda o: _execute(check_command, o, timeout, isolation))
    result.evidence_items.append({"evidence_kind": "characterization", "commit": tests_commit, "command": " ".join(check_command),
                            "result": "passed" if green else "failed",
                            "reason": "" if green else "characterization tests red on the old state"})
    if not green:
        result.passed = False
        result.reasons.append("The characterization tests are already red on the old state; they do not record today's "
                                "behavior")
    changed = sorted(set(gitops.git(folder, "diff", "--name-only", tests_commit, "HEAD").stdout.split()) & set(test_files))
    if changed:
        result.passed = False
        result.reasons.append("characterization tests changed after recording: " + ", ".join(changed)
                                + ". A wanted change of behavior is a package of its own.")
    return result


def red_before_green_verify(folder: Path, base: str, keys: str | None, test_files: list[str],
                          check_command: list[str], timeout: int, isolation: dict[str, Any] | None = None,
                          earlier: dict[str, bool] | None = None) -> TrackResult:
    """Red before green (DI-70): the test files of the stage tests, as the test author last
    wrote them (commit ``keys``), are put onto the state before the package (``base``). If
    the implementer changes them afterwards, the marker of the evidence gate already halts. There the check command must be red, otherwise the new tests
    prove nothing that only the implementation achieves. ``earlier`` remembers the result per ``keys``
    (commit of the last tests; ``True`` means: was red)."""
    result = TrackResult()
    contents = {}
    for file in test_files if keys else []:
        run = gitops.git(folder, "show", f"{keys}:{file}", verify=False)
        if run.returncode == 0:
            contents[file] = run.stdout
    present = sorted(contents)
    if not keys or not present:
        result.evidence_items.append({"evidence_kind": "red_before_green", "result": "not_checked",
                                "reason": "the stage tests changed no test file"})
        return result
    red = (earlier or {}).get(keys)
    if red is None:
        def work(snapshot: Path) -> tuple[bool, str]:
            for file in present:
                target = snapshot / file
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(contents[file], encoding="utf-8", newline="")
            return _execute(check_command, snapshot, timeout, isolation)

        green, _ = _with_snapshot(folder, base, work)
        red = not green
    result.evidence_items.append({"evidence_kind": "red_before_green", "commit": keys, "command": " ".join(check_command),
                            "result": "passed" if red else "failed",
                            "reason": "" if red else "new tests already green before the implementation"})
    if not red:
        result.passed = False
        result.reasons.append("The new tests (" + ", ".join(present) + ") are already green without the implementation. "
                                "They prove no new behavior: at least one test per criterion must fail without the "
                                "implementation.")
    return result


def performance_verify(repo: Path, folder: Path, base: str, measure_command: Any, spec: dict[str, Any], timeout: int,
                     isolation: dict[str, Any] | None = None) -> TrackResult:
    result = TrackResult()
    try:
        command = check_command_read(measure_command)
    except DirigentError as error:
        result.passed = False
        result.reasons.append(f"track performance needs a measure_command in the project file: {error}")
        return result
    runs = max(1, int(spec.get("runs", STANDARD_RUNS)))
    smaller_better = str(spec.get("direction", "smaller")) != "larger"
    try:
        previously = _with_snapshot(repo, base, lambda o: measure(command, o, runs, timeout, isolation))
        after = measure(command, folder, runs, timeout, isolation)
    except DirigentError as error:
        result.passed = False
        result.reasons.append(str(error))
        return result
    gain = (previously.median - after.median) if smaller_better else (after.median - previously.median)
    noise = max(previously.spread, after.spread)
    passed = gain > noise
    result.evidence_items.append({"evidence_kind": "measurement", "commit": after.commit, "command": " ".join(command),
                            "result": "passed" if passed else "failed",
                            "reason": f"before {previously.text()}; after {after.text()}; gain {gain:g}, range {noise:g}",
                            "values_before": previously.values, "values_after": after.values})
    if not passed:
        result.passed = False
        result.reasons.append(f"No improvement beyond the spread: before {previously.text()}, after {after.text()}")
    return result


def assignment_text(track: str) -> str:
    if track == "refactor":
        return ("## Track: refactor\nThe observable behavior stays the same. Stage tests: characterization tests that record "
                "today's behavior (normal cases, edge cases, error paths, output verbatim); they must "
                "be green on the old state. Afterwards nobody changes these tests; the evidence gate checks both. "
                "Odd behavior that the tests record belongs in the note as an open question, not corrected.")
    if track == "performance":
        return ("## Track: performance\nThe target is a metric, measured with the measure_command of the project. The Dirigent measures "
                "before and after the same way; an improvement counts only when it is larger than the spread. First "
                "measure the cause (profiler, query plan), then change. Existing tests stay green.")
    return ""
