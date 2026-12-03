"""Git calls of the Dirigent. Always as a list of arguments, never through a shell."""

from __future__ import annotations

import subprocess
from pathlib import Path

from .common import DirigentError, home, path_normal

IDENTITY = ["-c", "user.name=Dirigent", "-c", "user.email=dirigent@localhost", "-c", "commit.gpgsign=false"]


def hardening() -> list[str]:
    """Git on the machine never runs code an executor could have written:
    no hooks (a path that does not exist) and no fsmonitor (security review
    of 29.11.2026, finding S-01)."""
    return ["-c", f"core.hooksPath={home() / 'no-hooks'}", "-c", "core.fsmonitor=false"]


def pointer_verify(folder: Path) -> None:
    """A work folder of the Dirigent must point to a Git directory outside
    itself. Otherwise an executor could slip in its own configuration
    that Git on the machine runs (finding S-01)."""
    try:
        folder_real = Path(folder).resolve()
        home_real = home().resolve()
    except OSError:
        return
    if home_real not in folder_real.parents:
        return
    pointer = folder_real / ".git"
    if not pointer.exists():
        return
    if not pointer.is_file():
        raise DirigentError(f"{pointer} is no longer a worktree pointer; leave the work folder discarded")
    text = pointer.read_text(encoding="utf-8", errors="replace").strip()
    target = Path(text.split(":", 1)[1].strip()) if text.startswith("gitdir:") else None
    if target is None:
        raise DirigentError(f"{pointer} contains no gitdir pointer")
    target = (folder_real / target).resolve() if not target.is_absolute() else target.resolve()
    if target == folder_real or folder_real in target.parents or home_real in target.parents:
        raise DirigentError(f"{pointer} points into a writable folder ({target})")


def git(folder: Path, *arguments: str, verify: bool = True) -> subprocess.CompletedProcess[str]:
    pointer_verify(folder)
    result = subprocess.run(
        ["git", *hardening(), *arguments],
        cwd=folder,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if verify and result.returncode != 0:
        raise DirigentError(f"git {' '.join(arguments)} failed: {result.stderr.strip()}")
    return result


def is_repository(folder: Path) -> bool:
    return git(folder, "rev-parse", "--git-dir", verify=False).returncode == 0


def commit_of(folder: Path, ref: str = "HEAD") -> str | None:
    result = git(folder, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", verify=False)
    return result.stdout.strip() or None


def file_in_snapshot(folder: Path, ref: str, path: str) -> str | None:
    result = git(folder, "show", f"{ref}:{path}", verify=False)
    return result.stdout if result.returncode == 0 else None


def ignored_files(folder: Path) -> list[str]:
    """New files that Git ignores. They count for locked paths too."""
    status = git(folder, "status", "--porcelain=v1", "-z", "--ignored=matching", "-uall")
    paths: list[str] = []
    for entry in status.stdout.split("\0"):
        if not entry.startswith("!! "):
            continue
        path = entry[3:]
        if path.endswith("/"):
            base = folder / path
            paths += [str(d.relative_to(folder)) for d in base.rglob("*") if d.is_file()]
        else:
            paths.append(path)
    return sorted(path_normal(p) for p in paths)


def changed_files(folder: Path, base: str) -> list[str]:
    """All paths changed since ``base``: committed, staged,
    changed and new (without ignored files)."""
    paths: set[str] = set()
    committed = git(folder, "diff", "--name-only", "-z", base, "HEAD")
    paths.update(p for p in committed.stdout.split("\0") if p)
    status = git(folder, "status", "--porcelain=v1", "-z", "-uall")
    entries = status.stdout.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        if not entry:
            i += 1
            continue
        key_id, path = entry[:2], entry[3:]
        paths.add(path)
        if key_id[0] in "RC":  # rename: the old path follows
            i += 1
            if i < len(entries) and entries[i]:
                paths.add(entries[i])
        i += 1
    return sorted(path_normal(p) for p in paths)


def diff_text(folder: Path, base: str, limit: int = 200_000) -> tuple[str, bool]:
    """Diff since ``base`` including new files. Second value: truncated."""
    git(folder, "add", "-A", "--intent-to-add", verify=False)
    text = git(folder, "diff", base, verify=False).stdout
    if len(text) > limit:
        return text[:limit], True
    return text, False


def diff_overview(folder: Path, base: str) -> str:
    """Short overview of the diff since ``base`` (files and changed lines)."""
    git(folder, "add", "-A", "--intent-to-add", verify=False)
    return git(folder, "diff", "--stat=120", base, verify=False).stdout


def is_ancestor(folder: Path, earlier: str, later: str = "HEAD") -> bool:
    return git(folder, "merge-base", "--is-ancestor", earlier, later, verify=False).returncode == 0


def commit_all(folder: Path, message: str) -> str | None:
    """Commits all changes in the work folder. Returns the new commit
    or None if there was nothing to commit."""
    git(folder, "add", "-A")
    if git(folder, "diff", "--cached", "--quiet", verify=False).returncode == 0:
        return None
    git(folder, *IDENTITY, "commit", "-q", "--no-verify", "-m", message)
    return commit_of(folder)


def reset(folder: Path, commit: str) -> None:
    """Discards all changes since ``commit`` in the work folder."""
    git(folder, "reset", "-q", "--hard", commit)
    git(folder, "clean", "-q", "-fd")


def worktree_create(repo: Path, folder: Path, branch: str, base: str) -> None:
    folder.parent.mkdir(parents=True, exist_ok=True)
    if commit_of(repo, f"refs/heads/{branch}"):
        git(repo, "worktree", "add", "-q", str(folder), branch)
    else:
        git(repo, "worktree", "add", "-q", "-b", branch, str(folder), base)


def worktree_remove(repo: Path, folder: Path) -> None:
    git(repo, "worktree", "remove", str(folder))  # never forced (DI-20)


def worktrees(repo: Path) -> list[dict[str, str]]:
    result = git(repo, "worktree", "list", "--porcelain")
    listing: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in result.stdout.splitlines():
        if not line:
            if current:
                listing.append(current)
            current = {}
            continue
        keys, _, value = line.partition(" ")
        current[keys] = value
    if current:
        listing.append(current)
    return listing


def is_contained(repo: Path, commit: str, target: str) -> bool:
    return git(repo, "merge-base", "--is-ancestor", commit, target, verify=False).returncode == 0


def is_tidy(folder: Path) -> bool:
    return not git(folder, "status", "--porcelain", "-uall").stdout.strip()


def local_exclude(folder: Path, pattern: str) -> None:
    """Adds a pattern to the local exclude list of the work folder."""
    git_dir = Path(git(folder, "rev-parse", "--git-path", "info/exclude").stdout.strip())
    if not git_dir.is_absolute():
        git_dir = folder / git_dir
    git_dir.parent.mkdir(parents=True, exist_ok=True)
    so_far = git_dir.read_text(encoding="utf-8") if git_dir.exists() else ""
    if pattern not in so_far.splitlines():
        git_dir.write_text(so_far + ("" if so_far.endswith("\n") or not so_far else "\n") + pattern + "\n", encoding="utf-8")
