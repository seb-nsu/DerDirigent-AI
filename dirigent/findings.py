"""Findings are data the Dirigent can evaluate without a model."""

from __future__ import annotations

from typing import Any

KINDS = {"error", "risk", "load", "test_missing", "rule", "lean", "deviation"}
# Cause of a finding (idea from openrig, wave-sdlc.md): ``context`` means the
# assignment lacked something (criterion, role text, provided files); the remedy
# belongs in the backlog or the playbook. ``verdict`` means the information was there
# and the work was still wrong; the remedy is a check.
CAUSES = {"context", "verdict"}
SEVERITIES = {"critical", "important", "cosmetic"}
STATUS = {"open", "fixed", "rejected"}


def verify(raw: Any, role: str, number: int) -> tuple[dict[str, Any] | None, str | None]:
    """Checks a finding. Returns (finding, None) or (None, open question).

    A finding without a concrete case is not accepted as a finding but kept
    as an open question ("no case, no finding").
    """
    if not isinstance(raw, dict):
        return None, f"{role}: finding without the fixed format: {str(raw)[:300]}"
    case = str(raw.get("case") or "").strip()
    title = str(raw.get("proposal") or raw.get("title") or raw.get("text") or "").strip()
    if not case:
        return None, f"{role}: without a concrete case: {title[:300] or 'no text'}"
    kind = str(raw.get("kind", "")).strip().lower()
    severity = str(raw.get("severity", "")).strip().lower()
    finding = {
        "key_id": str(raw.get("key_id") or raw.get("id") or f"{role[:3].upper()}-{number:02d}"),
        "role": role,
        "kind": kind if kind in KINDS else "error",
        "severity": severity if severity in SEVERITIES else "important",
        "blocked": bool(raw.get("blocked", severity == "critical")),
        "case": case[:2000],
        "location": str(raw.get("location") or "")[:500],
        "proposal": title[:2000],
        "status": "open",
    }
    cause = str(raw.get("cause") or "").strip().lower()
    if cause in CAUSES:
        finding["cause"] = cause
    if kind not in KINDS:
        finding["notice"] = f"unknown kind {kind!r}, kept as error"
    return finding, None


def blocking(findings: list[dict[str, Any]], cross_check: list[str]) -> list[dict[str, Any]]:
    """Blocking are open findings that are proposed as blocking and
    whose severity is cross-checked at this strictness."""
    return [
        b for b in findings if b.get("status") == "open" and b.get("blocked") and b.get("severity") in cross_check
    ]


def causes(findings: list[dict[str, Any]]) -> dict[str, int]:
    """Counts findings by cause: context, verdict, not given."""
    numeric = {"context": 0, "verdict": 0, "without": 0}
    for b in findings:
        numeric[b.get("cause") if b.get("cause") in CAUSES else "without"] += 1
    return numeric


def listing_text(findings: list[dict[str, Any]]) -> str:
    lines = []
    for b in findings:
        lines.append(
            f"- {b['key_id']} [{b['kind']}, {b['severity']}] case: {b['case']} | location: {b.get('location') or 'missing'} | proposal: {b.get('proposal') or 'missing'}"
        )
    return "\n".join(lines)
