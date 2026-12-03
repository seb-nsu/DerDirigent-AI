"""Create and check the public state (DI-60).

Copies all files Git tracks into a target folder, leaves out the
excluded ones and then searches every text file for forbidden
words. The word list lies outside the repository (one line per word,
``#`` for comments), so that it reveals nothing itself. A line with ``!`` at the
start names an allowed string, such as the address of a public
repository; it is removed from every line before the search. Fixed
patterns for mail addresses and drive paths come on top. A hit aborts and names
file and line; the target folder then stays for inspection.

    python tools/publish.py TARGET --words ~/.dirigent/forbidden.txt

If ``gitleaks`` is on the machine, it also runs over the target folder.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dirigent.gitops import git  # noqa: E402  (Git only through gitops, S-01)

# Files with a personal history of origin that do not become public
EXCLUDED = ("docs/concept/decisions.md",)
ALLOWED_MAIL = re.compile(r"@([\w-]+\.)*(example(\.(org|com|net))?|anthropic\.com|users\.noreply\.github\.com)$", re.I)
MAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
# C: is the usual Windows path in examples; other drives point to a machine of one's own
DRIVE = re.compile(r"\b[D-Z]:\\\\?[A-Za-z]")


def words_read(file: Path | None) -> list[str]:
    if file is None:
        return []
    result = []
    for line in Path(file).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            result.append(line)
    return result


def files(source: Path) -> list[str]:
    output = git(source, "ls-files", "-z").stdout
    return [p for p in output.split("\0") if p]


def copy(source: Path, target: Path, exclude: tuple[str, ...] = EXCLUDED) -> list[str]:
    if target.exists() and any(target.iterdir()):
        raise SystemExit(f"{target} is not empty")
    copied = []
    for rel in files(source):
        if rel in exclude or not (source / rel).is_file():
            continue
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / rel, target / rel)
        copied.append(rel)
    return copied


def verify(folder: Path, words: list[str]) -> list[str]:
    """Hits as ``file:line: reason``; empty means clean. ``!`` entries are allowed strings."""
    allowed = [w[1:] for w in words if w.startswith("!") and len(w) > 1]
    pattern = [(w, re.compile(r"(?<![\w-])" + re.escape(w) + r"(?![\w])", re.I)) for w in words if not w.startswith("!")]
    hits = []
    for file in sorted(p for p in folder.rglob("*") if p.is_file() and ".git" not in p.parts):
        rel = file.relative_to(folder).as_posix()
        for w, m in pattern:
            if m.search(rel):
                hits.append(f"{rel}:0: word in path: {w}")
        try:
            text = file.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            for free in allowed:
                line = re.sub(re.escape(free), " ", line, flags=re.I)
            for w, m in pattern:
                if m.search(line):
                    hits.append(f"{rel}:{number}: word: {w}")
            for mail in MAIL.finditer(line):
                if not ALLOWED_MAIL.search(mail.group(0)) and not mail.group(0).startswith("git@"):
                    hits.append(f"{rel}:{number}: mail address")
            if DRIVE.search(line):
                hits.append(f"{rel}:{number}: drive path")
    return hits


def gitleaks(folder: Path) -> int | None:
    program = shutil.which("gitleaks")
    if not program:
        return None
    return subprocess.run([program, "detect", "--no-git", "--source", str(folder), "--redact", "-v"],
                          stdin=subprocess.DEVNULL).returncode


def main(argv: list[str] | None = None) -> int:
    a = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    a.add_argument("target", type=Path)
    a.add_argument("--words", type=Path, help="file with forbidden words, outside the repository")
    a.add_argument("--source", type=Path, default=ROOT)
    args = a.parse_args(argv)
    if args.words and args.words.resolve().is_relative_to(args.source.resolve()):
        print("The word list must not lie in the repository.")
        return 2
    copied = copy(args.source.resolve(), args.target.resolve())
    hits = verify(args.target, words_read(args.words))
    for t in hits:
        print(t)
    leak = gitleaks(args.target)
    print(f"{len(copied)} files copied, {len(hits)} hits, gitleaks: "
          + ("not installed" if leak is None else ("clean" if leak == 0 else "found")))
    return 1 if hits or leak else 0


if __name__ == "__main__":
    raise SystemExit(main())
