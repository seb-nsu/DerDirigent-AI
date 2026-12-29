"""Check the version before merge and release (DI-87, DI-88).

    python tools/version_check.py                      # do the places that name the version agree?
    python tools/version_check.py --base origin/main   # did the version rise with a shipped file?
    python tools/version_check.py --tag v1.1.0         # may this tag be built?
    python tools/version_check.py --notes              # section of this version from CHANGELOG.md

Shipped is what is in the installed package: ``dirigent/`` and ``pyproject.toml``. Compared is with the
newest release tag contained in the current state. As long as there is none, with the common ancestor
of ``--base``; then every pull request that changes a shipped file raises the version itself.

Idea from obra/superpowers (MIT), scripts/bump-version.sh --check, state 522986d; own code. There the
check compares the places that name the version; the comparison with the last release is our addition.
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dirigent.common import fits  # noqa: E402
from dirigent.gitops import commit_of, file_in_snapshot, git  # noqa: E402  (Git only through gitops, S-01)

SHIPPED = ["dirigent/**", "pyproject.toml"]
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def number(text: str) -> tuple[int, ...]:
    hit = VERSION.fullmatch(text or "")
    if not hit:
        raise SystemExit(f"version {text!r} is not of the form 1.2.3")
    return tuple(map(int, hit.groups()))


def of_pyproject(text: str) -> str:
    return str(tomllib.loads(text)["project"]["version"])


def versions(root: Path) -> dict[str, str]:
    """Every place that names the version."""
    init = re.search(r'^__version__ = "([^"]+)"', (root / "dirigent" / "__init__.py").read_text(encoding="utf-8"), re.MULTILINE)
    return {"pyproject.toml": of_pyproject((root / "pyproject.toml").read_text(encoding="utf-8")),
            "dirigent/__init__.py": init.group(1) if init else "missing"}


def reference(root: Path, base: str | None) -> tuple[str, str] | None:
    """(name, commit) to compare with: the newest release tag, otherwise the common ancestor with ``base``."""
    tags = [t for t in git(root, "tag", "--merged", "HEAD", "--list", "v*").stdout.split() if VERSION.fullmatch(t[1:])]
    if tags:
        tag = max(tags, key=lambda t: number(t[1:]))
        return tag, commit_of(root, f"refs/tags/{tag}") or ""
    if not base:
        return None
    ancestor = git(root, "merge-base", base, "HEAD", verify=False).stdout.strip()
    if not ancestor:
        raise SystemExit(f"no common ancestor with {base}; is the whole history there (fetch-depth: 0)?")
    return base, ancestor


def raised(root: Path, base: str | None) -> list[str]:
    """Defects when a shipped file changed but the version did not rise."""
    found = reference(root, base)
    if found is None:
        return []
    name, commit = found
    changed = [p for p in git(root, "diff", "--name-only", "--no-renames", "-z", commit).stdout.split("\0") if p and fits(p, SHIPPED)]
    before, now = of_pyproject(file_in_snapshot(root, commit, "pyproject.toml") or ""), versions(root)["pyproject.toml"]
    if number(now) < number(before):
        return [f"version {now} is lower than {before} of {name}"]
    if changed and number(now) == number(before):
        return [f"{len(changed)} shipped file(s) changed since {name}, but the version is still {now}: " + ", ".join(changed[:10])
                + ". Raise it in " + " and ".join(versions(root))]
    return []


def section(root: Path, version: str) -> tuple[str, str] | None:
    """(rest of the heading, text) of a version in the CHANGELOG."""
    text = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    hit = re.search(rf"^## \[{re.escape(version)}\](.*?)$\n(.*?)(?=^## \[|\Z)", text, re.MULTILINE | re.DOTALL)
    return (hit.group(1).strip(" –-"), hit.group(2).strip()) if hit else None


def releasable(root: Path, tag: str) -> list[str]:
    version = versions(root)["pyproject.toml"]
    if tag != f"v{version}":
        return [f"tag {tag} does not match the version {version}; expected is v{version}"]
    found = section(root, version)
    if not found or not re.fullmatch(r"\d{4}-\d\d-\d\d", found[0]) or not found[1]:
        return [f"CHANGELOG.md has no filled section “## [{version}] – YYYY-MM-DD”"]
    return []


def main(arguments: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description="Check the version before merge and release")
    parser.add_argument("--base", help="branch to compare with as long as there is no release tag")
    parser.add_argument("--tag", help="check whether this tag may be built")
    parser.add_argument("--notes", action="store_true", help="print the section of the version from the CHANGELOG")
    a = parser.parse_args(arguments)
    places = versions(root)
    if a.notes:
        print((section(root, places["pyproject.toml"]) or ("", ""))[1])
        return 0
    defects = []
    if len(set(places.values())) > 1:
        defects.append("the version differs: " + ", ".join(f"{k} {v}" for k, v in places.items()))
    number(places["pyproject.toml"])
    defects += releasable(root, a.tag) if a.tag else raised(root, a.base)
    for defect in defects:
        print(f"✗ {defect}")
    if not defects:
        print(f"✓ version {places['pyproject.toml']}")
    return 1 if defects else 0


if __name__ == "__main__":
    raise SystemExit(main())
