"""The status in docs/backlog.csv is backed by the code: every item names the tests that prove it."""

import csv
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _tests() -> set[str]:
    return {f"{file.name}::{name}" for file in (ROOT / "tests").glob("test_*.py")
            for name in re.findall(r"^def (test_\w+)", file.read_text(encoding="utf-8"), re.MULTILINE)}


def test_every_status_names_existing_evidence():
    present, defects = _tests(), []
    with (ROOT / "docs" / "backlog.csv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file, delimiter=";"))
    assert rows
    for row in rows:
        if None in row or None in row.values():
            defects.append(f"{row['id']}: wrong number of columns")
            continue
        evidence = row["evidence"].split()
        missing = [e for e in evidence if e not in present]
        if missing:
            defects.append(f"{row['id']}: no such test {', '.join(missing)}")
        if row["status"] not in ("open", "partly", "done"):
            defects.append(f"{row['id']}: unknown status {row['status']}")
        if row["status"] == "open":
            continue
        if not evidence:
            defects.append(f"{row['id']}: {row['status']} without evidence")
        if not re.fullmatch(r"\d+\.\d+\.\d+", row["release"]):
            defects.append(f"{row['id']}: release {row['release']!r} is no version")
        if (row["status"] == "partly") != bool(row["gap"]):
            defects.append(f"{row['id']}: exactly the status partly names a gap")
    assert defects == []
