"""Gates of kind ``code``: diff check and evidence gate. Pure code without a model."""

from __future__ import annotations

import platform
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import gitops, loopguard, redact
from .executor.contract import process_execute, environment_build
from .common import DirigentError, hash_text, fits, text_write
from . import isolation as isolation_mod
from .project import Project, check_command_read

NOTES_DIR = ".dirigent-notes"


@dataclass
class DiffVerdict:
    changed: list[str]
    locked: list[str]
    outside: list[str]

    @property
    def violation(self) -> bool:
        return bool(self.locked or self.outside)

    def text(self) -> str:
        parts = []
        if self.locked:
            parts.append("locked paths changed: " + ", ".join(self.locked[:20]))
        if self.outside:
            parts.append("outside the write area: " + ", ".join(self.outside[:20]))
        return "; ".join(parts)


def diff_verify(changed: list[str], write_area: list[str], locked: list[str],
                 ignored: list[str] | None = None) -> DiffVerdict:
    """Compares changed paths with the write area and the locked paths (DI-13).

    A read-only step has an empty write area; every change is then
    a violation. Locked paths take precedence over every write area.
    """
    paths = [p for p in changed if not p.startswith(NOTES_DIR + "/")]
    hidden = [p for p in (ignored or []) if not p.startswith(NOTES_DIR + "/")]
    return DiffVerdict(
        changed=paths,
        locked=sorted({p for p in paths + hidden if fits(p, locked)}),
        outside=[p for p in paths if not fits(p, write_area)],
    )


@dataclass
class EvidenceResult:
    verdict: str  # passed, failed, skipped
    commit: str | None
    reasons: list[str] = field(default_factory=list)
    marked: list[str] = field(default_factory=list)
    no_work: bool = False
    output: str = ""
    evidence_items: list[dict[str, Any]] = field(default_factory=list)


def environment_text() -> str:
    return f"{platform.system()} {platform.release()}, Python {sys.version.split()[0]}"


def evidence_gate(
    project: Project,
    workdir: Path,
    package_id: str,
    gate: dict[str, Any],
    work_paths: list[str],
    check_config: list[str],
    approved_marked: bool,
    timeout: int = 1800,
    isolation: dict[str, Any] | None = None,
    traceability: dict[str, Any] | None = None,
    criteria: int = 0,
    focus: int = 0,
) -> EvidenceResult:
    check = gate.get("check") or {}
    commit = gitops.commit_of(workdir)
    result = EvidenceResult(verdict="passed", commit=commit)

    # Check command from the project file on the main branch, never from the work folder.
    command: list[str] | None = None
    if check.get("check_command", True):
        try:
            command = check_command_read(project.settings_main_branch().get("check_command"))
        except DirigentError as error:
            result.verdict = "skipped"
            result.reasons.append(f"check command skipped: {error}")
            result.evidence_items.append(_evidence("check_command", commit, None, "skipped", str(error)))
            return result

    if check.get("no_work_is_red", True) and not work_paths:
        result.no_work = True
        result.verdict = "failed"
        result.reasons.append("no work: the implementer changed nothing")

    if check.get("check_config_mark", True):
        result.marked = [p for p in work_paths if fits(p, check_config)]
        if result.marked and not approved_marked:
            result.reasons.append("implementer changed tests or check configuration: " + ", ".join(result.marked))

    for file in check.get("required_files") or []:
        present = (workdir / file).exists()
        result.evidence_items.append(_evidence("file", commit, file, "passed" if present else "failed",
                                      "" if present else "missing"))
        if not present:
            result.verdict = "failed"
            result.reasons.append(f"required file {file} missing")

    if traceability and traceability.get("required") and criteria:
        absent = traceability_verify(workdir, package_id, criteria, traceability.get("pattern"))
        result.evidence_items.append(_evidence("traceability", commit, None, "failed" if absent else "passed",
                                      ", ".join(absent)))
        if absent:
            result.verdict = "failed"
            result.reasons.append(
                f"traceability: no test names {package_id} together with " + ", ".join(absent)
                + f" (package id and criterion in the test name or a comment on the same line, e.g. \"{package_id} K1\")")

    if focus:
        # DI-80: the number comes from the checked plan in the journal, not from the work folder.
        absent = traceability_verify(workdir, package_id, focus, (traceability or {}).get("pattern"), letter="f")
        result.evidence_items.append(_evidence("review_focus", commit, None, "failed" if absent else "passed",
                                      ", ".join(absent)))
        if absent:
            result.verdict = "failed"
            result.reasons.append(
                f"review focus: no test names {package_id} together with " + ", ".join(absent)
                + f" (in the test name or a comment on the same line, e.g. \"{package_id} F1\")")

    if command is not None:
        # In a container without net when the envelope requires isolation (DI-37).
        run = isolation_mod.execute(isolation, command, workdir,
                                          environment_build([], {"PYTHONDONTWRITEBYTECODE": "1"}), timeout,
                                          net=(isolation or {}).get("check_command_net", "none"))
        output = redact.text(run.output + ("\n" if run.output and run.error else "") + run.error)
        result.output = output[-20000:]
        green = run.code == 0 and not run.aborted
        evidence_path = project.store / "evidence_items" / package_id / f"{(commit or 'without')[:12]}-check_command.txt"
        text_write(evidence_path, f"$ {' '.join(command)}\n# Commit {commit}\n# {environment_text()}\n# exit code {run.code}\n\n{output}")
        evidence = _evidence("check_command", commit, " ".join(command), "passed" if green else "failed",
                       run.aborted or ("" if green else f"exit code {run.code}"))
        evidence["file"] = str(evidence_path.relative_to(project.path)).replace("\\", "/")
        evidence["output_hash"] = hash_text(output)
        evidence["marked"] = bool(result.marked)
        evidence["call"] = loopguard.pair(" ".join(command), None if green else output)
        result.evidence_items.append(evidence)
        if not green:
            result.verdict = "failed"
            result.reasons.append(f"check command red ({run.aborted or f'exit code {run.code}'})")
        else:
            extra_verify(project, workdir, package_id, commit, result, timeout, isolation)
    return result


def extra_verify(project: Project, workdir: Path, package_id: str, commit: str | None, result: EvidenceResult,
                   timeout: int, isolation: dict[str, Any] | None = None) -> None:
    """Extra checks from the project file on the main branch (DI-65), e.g. a backlog check or an
    accessibility test. Each is an existing program without a shell. If the program is missing,
    the evidence says "not_checked" and halts nothing; ``blocked: true`` turns a red result
    into a red gate, otherwise it is a notice for review and acceptance."""
    import shutil

    specs = project.settings_main_branch().get("extra_checks") or []
    if not isinstance(specs, list):
        raise DirigentError("extra_checks must be a list")
    for spec in specs:
        if not isinstance(spec, dict) or not spec.get("name"):
            raise DirigentError("every extra check needs name and command")
        name = str(spec["name"])
        command = check_command_read(spec.get("command"))
        program = command[0]
        if not (shutil.which(program) or (workdir / program).is_file() or Path(program).is_absolute() and Path(program).is_file()):
            result.evidence_items.append({**_evidence("extra", commit, " ".join(command), "not_checked", f"{program} not installed"),
                                    "name": name})
            continue
        run = isolation_mod.execute(isolation, command, workdir,
                                          environment_build([], {"PYTHONDONTWRITEBYTECODE": "1"}),
                                          int(spec.get("timeout_seconds", timeout)),
                                          net=(isolation or {}).get("check_command_net", "none"))
        output = redact.text(run.output + ("\n" if run.output and run.error else "") + run.error)
        green = run.code == 0 and not run.aborted
        short = "".join(z if z.isalnum() or z in "-_" else "-" for z in name)[:40]
        path = project.store / "evidence_items" / package_id / f"{(commit or 'without')[:12]}-extra-{short}.txt"
        text_write(path, f"$ {' '.join(command)}\n# Commit {commit}\n# exit code {run.code}\n\n{output}")
        evidence = _evidence("extra", commit, " ".join(command), "passed" if green else "failed",
                       run.aborted or ("" if green else f"exit code {run.code}"))
        evidence.update(name=name, file=str(path.relative_to(project.path)).replace("\\", "/"),
                     blocked=bool(spec.get("blocked")))
        result.evidence_items.append(evidence)
        if not green and spec.get("blocked"):
            result.verdict = "failed"
            result.reasons.append(f"extra check {name} red ({evidence['reason']})\n" + output[-3000:])


TEST_PATTERNS = ["tests/**", "test/**", "**/test_*.py", "**/*_test.py", "**/*_test.go", "**/*.test.*", "**/*.spec.*",
               "**/__tests__/**"]


def traceability_verify(folder: Path, package_id: str, criteria: int, pattern: list[str] | None = None,
                        letter: str = "k") -> list[str]:
    """Criteria without a test that names them (DI-55). Pure code: a line of a test file must contain the
    package id and ``K<n>``, e.g. ``def test_di12_k1`` or ``# DI-12 K1``. With ``letter="f"`` the same for the cases of the review focus (DI-80)."""
    import re

    key_id = re.sub(r"[^a-z0-9]", "", package_id.lower())
    files = [p for p in gitops.git(folder, "ls-files", verify=False).stdout.splitlines() if fits(p, pattern or TEST_PATTERNS)]
    found: set[int] = set()
    for rel in files:
        try:
            text = (folder / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.lower().splitlines():
            if not re.search(re.escape(key_id) + r"(?!\d)", re.sub(r"[^a-z0-9]", "", line)):
                continue
            for word in re.split(r"[^a-z0-9]+", line):
                if re.fullmatch(letter + r"\d+", word):
                    found.add(int(word[1:]))
    return [f"{letter.upper()}{n}" for n in range(1, criteria + 1) if n not in found]


def _evidence(kind: str, commit: str | None, command: str | None, result: str, reason: str) -> dict[str, Any]:
    return {"evidence_kind": kind, "commit": commit, "command": command, "environment": environment_text(),
            "result": result, "reason": reason}


def evidence_valid(evidence: dict[str, Any] | None, head: str | None) -> bool:
    """Evidence applies to one snapshot: after every change the evidence expires."""
    return bool(evidence and evidence.get("result") == "passed" and head and evidence.get("commit") == head)
