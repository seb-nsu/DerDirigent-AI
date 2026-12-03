"""DI-71: every event carries a signature with a key outside the repository."""

from __future__ import annotations

import json
import os

from dirigent import cli, journal
from dirigent.common import hash_text, home, canonical


def test_di71_k1_events_are_signed_and_checkable(project, machine, capsys):
    machine().run("P-001")
    events = project.journal.read()
    assert all("sig" in e for e in events)
    if os.name != "nt":  # Windows has no POSIX file permissions; there the user profile protects it
        assert (home() / "keys" / "journal.key").stat().st_mode & 0o777 == 0o600
    assert cli.main(["journal-verify", project.name]) == 0
    assert "Signatures in order" in capsys.readouterr().out


def test_di71_k2_error_case_new_computed_chain_becomes_detected(project, machine, capsys):
    machine().run("P-001")
    lines = project.journal.path.read_text(encoding="utf-8").splitlines()
    # Someone changes an event and recomputes the whole chain, but does not know the key.
    previously, new = journal.START, []
    for i, line in enumerate(lines):
        e = json.loads(line)
        if i == 2:
            e["stage"] = "forged"
        e["previously"] = previously
        e["hash"] = journal.event_hash(e)
        previously = e["hash"]
        new.append(canonical(e))
    project.journal.path.write_text("\n".join(new) + "\n", encoding="utf-8")
    project.journal.read()  # the chain alone is consistent again
    assert cli.main(["journal-verify", project.name]) == 1
    output = capsys.readouterr().out
    assert "Wrong signature" in output and "no. 3" in output


def test_di71_old_events_without_signature_stay_readable():
    e = {"no": 1, "time": "x", "kind": "notice", "previously": journal.START}
    e["hash"] = journal.event_hash(e)
    assert e["hash"] == hash_text(canonical({k: v for k, v in e.items() if k != "hash"}))
    snapshot = journal.signatures_verify([e], b"k" * 32)
    assert snapshot["without_signature"] == [1] and snapshot["wrong"] == []
