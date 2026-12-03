"""Comparison runs (DI-12) and reuse through the fingerprint (DI-21)."""

import json

from dirigent import comparison
from dirigent.playbook import Playbook
from dirigent.executor import Mock, Directory
from dirigent.common import home

TESTS = """import unittest
from calculator import summe


class K(unittest.TestCase):
    def test_k1(self):
        self.assertEqual(summe(2, 3), 5)

    def test_fehlerfall(self):
        with self.assertRaises(TypeError):
            summe("a", 1)
"""
CODE = "def summe(a, b):\n    if not all(isinstance(x, (int, float)) for x in (a, b)):\n        raise TypeError('Zahlen')\n    return a + b\n"


def _script():
    return {"cost": 0.01, "steps": {
        "tests.test_author": [{"files": {"tests/test_calculator.py": TESTS}}],
        "implementation.implementer": [{"files": {"calculator.py": CODE}}],
        "review": [{"verdict": "passed", "findings": [{"kind": "lean", "severity": "cosmetic", "case": "x", "proposal": "y"}]}],
        "acceptance.reality-checker": [{"verdict": "accepted"}],
    }}


def _sides():
    return [comparison.Side.read("A", "ausfuehrer=attrappe,modell=m-a,abnahme_modell=m-b"),
            comparison.Side.read("B", "ausfuehrer=attrappe,modell=m-c,abnahme_modell=m-d")]


def test_comparison_puts_side_by_side_and_used_again():
    flow = Playbook.load("software")
    directory = Directory({"mock": Mock(_script())})
    report = comparison.compare(flow, _sides(), directory=directory)
    assert report["status"] == "analyzed" and report["rule"] == comparison.RULE
    a = report["results"]["A"][0]
    assert a["task"] == "A-01" and a["result"] == "passed" and a["gates_passed"]
    assert a["findings"] == {"lean": 2} and a["rounds"] == 0 and a["cost"]
    assert all(e["result"] in comparison.RESULTS for s in report["results"].values() for e in s)
    stored = json.loads(open(report["store"]).read())
    assert stored["task_set"] == report["task_set"]
    assert "A-01" in comparison.table(report)
    second = comparison.compare(flow, _sides(), directory=directory)
    assert all(e.get("reused") for e in second["results"]["A"])


def test_not_executed_page_decides_nothing_and_becomes_not_stored():
    flow = Playbook.load("software")
    directory = Directory({"mock": Mock(_script())})
    sides = [_sides()[0], comparison.Side.read("B", "ausfuehrer=gibtsnicht")]
    report = comparison.compare(flow, sides, directory=directory)
    assert all(e["result"] == "not_executed" and e["reason"] for e in report["results"]["B"])
    assert report["decision"].startswith("no decision")
    for task in comparison.tasks_load(flow)[0]:
        assert comparison.cache_read(comparison.fingerprint(flow, task, sides[1], 1)) is None


def test_fingerprint_changes_self_with_each_field():
    flow = Playbook.load("software")
    task = comparison.tasks_load(flow)[0][0]
    side = _sides()[0]
    base = comparison.fingerprint(flow, task, side, 1)
    assert comparison.fingerprint(flow, {**task, "package": "X"}, side, 1) != base
    assert comparison.fingerprint(flow, task, comparison.Side("A", "mock", "m-z", None, "m-b"), 1) != base
    assert comparison.fingerprint(flow, task, comparison.Side("A", "other", "m-a", None, "m-b"), 1) != base
    assert comparison.fingerprint(flow, task, side, 2) != base


def test_fingerprint_changes_self_with_role_text(tmp_path):
    import shutil
    target = tmp_path / "package"
    shutil.copytree(Playbook.load("software").folder, target)
    a = Playbook.load(target)
    previously = a.fingerprint()
    (target / "roles" / "implementer.md").write_text("different", encoding="utf-8")
    assert Playbook.load(target).fingerprint() != previously


def test_damaged_store_applies_as_not_present():
    path = home() / "comparison-cache" / "abc.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken")
    assert comparison.cache_read("abc") is None
    path.write_text(json.dumps({"status": "running", "fingerprint": "abc"}))
    assert comparison.cache_read("abc") is None
