"""DI-68: process image of a playbook from package.json."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from dirigent import diagram, cli
from dirigent.playbook import Playbook


def test_di68_k1_mermaid_shows_stages_ways_back_and_optional():
    flow = Playbook.load("software")
    text = diagram.mermaid(flow)
    names = [s.name for s in flow.stages]
    for name in names:
        assert f"<b>{name}</b>" in text or f'["{name} · ' in text
    evidence, tests, implementation = (f"s{names.index(n)}" for n in ("evidence", "tests", "implementation"))
    assert f'{evidence} -. "tests_missing" .-> {tests}' in text
    assert f'{evidence} -. "failed" .-> {implementation}' in text
    classes = next(z for z in text.splitlines() if z.startswith("  class "))
    assert f"s{names.index('second_review')}" in classes.split()[1].split(",")
    review = names.index("review")
    assert f'subgraph s{review}["review · at the same time' in text and f's{review}r0["guardrails"]' in text
    assert "other model than implementation" in text and "other model family than implementation" in text
    assert "○ accessibility" in text and "backlog([Backlog])" in text


@pytest.mark.parametrize("name", ["software", "game", "documentation", "business_idea"])
def test_di68_svg_is_valid_xml(name):
    flow = Playbook.load(name)
    root = ET.fromstring(diagram.svg(flow))
    texts = [t.text for t in root.iter("{http://www.w3.org/2000/svg}text")]
    assert [f"{i + 1} {s.name.upper().replace('_', ' ')}" for i, s in enumerate(flow.stages)] == \
        [x for x in texts if x and x[0].isdigit() and x.split(" ", 1)[0].isdigit()]
    assert root.find("{http://www.w3.org/2000/svg}style") is not None  # light and dark scheme


def test_di68_k2_error_case_unknown_playbook(capsys):
    assert cli.main(["diagram", "does-not-exist"]) != 0
    assert "not found" in capsys.readouterr().err


def test_di68_diagram_in_repo_is_current():
    from pathlib import Path

    file = Path(__file__).resolve().parent.parent / "docs" / "images" / "flow-software.svg"
    assert file.read_text(encoding="utf-8") == diagram.svg(Playbook.load("software")), \
        "regenerate: dirigent diagram software --svg docs/images/flow-software.svg"
