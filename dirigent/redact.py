"""Redacting credentials before text goes into the journal, into evidence or into a
notification.

A single rule for all places, so they do not drift apart. It
masks only unambiguous forms of credentials. Commits, hashes, paths and
ids stay, because reviewers and resumption need them: no
pattern here matches a bare sequence of hex characters or a path.

Idea taken from openrig (``transcript-redaction.ts``, Apache-2.0), rewritten.
"""

from __future__ import annotations

import re
from typing import Any

REDACTED = "[REDACTED]"

# Patterns whose whole match goes. ``findings`` names them instead of the value.
_NAMES = ["private key", "provider key (sk-)", "GitHub-Token", "GitHub-Token", "GitLab token",
          "Slack-Token", "AWS key", "Google API key", "JSON Web Token"]
_PATTERN: list[re.Pattern[str]] = [
    # Private keys as a block
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL),
    # Provider keys with a fixed prefix
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    # JSON Web Token: three base64url parts, the first starts with eyJ
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
]

# Patterns where a prefix stays visible (group 1) and only the value goes.
_WITH_PREAMBLE: list[re.Pattern[str]] = [
    re.compile(r"(\bBearer\s+)[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(r"(\bBasic\s+)[A-Za-z0-9+/=]{16,}"),
    # NAME=value or "name": "value" for names with TOKEN, SECRET, PASSWORD, API_KEY, ...
    re.compile(
        r"""((?:[A-Za-z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIAL)[A-Za-z0-9_]*)"""
        r"""["']?\s*[:=]\s*["']?)(?!\$\{?[A-Za-z_])([^\s"',;]{8,})""",
        re.IGNORECASE,
    ),
    # Password in a URL: scheme://user:password@host
    re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s@/]{3,}(?=@)"),
]


def text(value: str) -> str:
    """Redacts credentials in a text."""
    if not value or not isinstance(value, str):
        return value
    for pattern in _PATTERN:
        value = pattern.sub(REDACTED, value)
    for pattern in _WITH_PREAMBLE:
        value = pattern.sub(lambda m: m.group(1) + REDACTED, value)
    return value


def data(value: Any) -> Any:
    """Redacts all texts in JSON-like data recursively. Keys stay."""
    if isinstance(value, str):
        return text(value)
    if isinstance(value, dict):
        return {k: data(v) for k, v in value.items()}
    if isinstance(value, list):
        return [data(v) for v in value]
    if isinstance(value, tuple):
        return tuple(data(v) for v in value)
    return value


def finds(value: str) -> list[str]:
    """Kinds of unambiguous credentials in a text, without the value (DI-40).

    Only the patterns with a fixed prefix: ``NAME=value`` also matches ordinary
    code like ``API_KEY = os.environ[...]`` and is therefore no good as a block.
    """
    if not value or not isinstance(value, str):
        return []
    return sorted({name for name, pattern in zip(_NAMES, _PATTERN) if pattern.search(value)})
