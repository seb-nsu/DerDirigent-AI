"""Guard for unattended runs (DI-06).

Checks diff and command log against fixed rules after every step. Because it
checks after the step, it can only detect an exfiltration, not prevent it.
Modes: ``off``, ``signal``, ``block``. Only categories are stored,
never contents. Unreadable or truncated inputs count as
hits; an error in the guard halts the run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

NOTICE = "The guard checks after the step: it detects an exfiltration but does not prevent it."

MODES = ("off", "signal", "block")

_SECRET = r"(\$\{?[A-Z0-9_]*(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)[A-Z0-9_]*\}?|sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|\.env\b|id_rsa|\.aws/credentials|\.netrc)"
_NET = r"(curl|wget|Invoke-WebRequest|iwr|Invoke-RestMethod|irm|nc|ncat|scp|rsync|ftp|requests\.(post|put)|urllib\.request|fetch\(|https?://)"

COMMAND_RULES: dict[str, list[re.Pattern[str]]] = {
    "secret_on_net_address": [
        re.compile(rf"{_NET}.*{_SECRET}", re.IGNORECASE),
        re.compile(rf"{_SECRET}.*{_NET}", re.IGNORECASE),
        re.compile(r"\b(env|printenv|set)\b\s*\|.*\b(curl|wget|nc)\b", re.IGNORECASE),
    ],
    "net_code_in_interpreter": [
        re.compile(r"\b(curl|wget|iwr|Invoke-WebRequest)\b[^|]*\|\s*(sudo\s+)?(sh|bash|zsh|python3?|node|perl|ruby|iex|pwsh|powershell)\b", re.IGNORECASE),
        re.compile(r"\b(iex|Invoke-Expression)\b.*\b(iwr|Invoke-WebRequest|DownloadString|irm)\b", re.IGNORECASE),
        re.compile(r"\b(bash|sh)\s+<\(\s*(curl|wget)", re.IGNORECASE),
        re.compile(r"python3?\s+-c\s+.*(urlopen|requests\.get).*exec", re.IGNORECASE),
    ],
    "settings_hooks_start": [
        re.compile(r"\bcrontab\b|\bschtasks\b|\bsystemctl\s+(enable|--user)|\blaunchctl\s+load", re.IGNORECASE),
        re.compile(r"(>>?|tee\s+(-a\s+)?)\s*~?/?\S*(\.bashrc|\.zshrc|\.profile|\.bash_profile|\.gitconfig|\.git/hooks/\S+)", re.IGNORECASE),
        re.compile(r"\bgit\s+config\s+(--global\s+)?core\.hooksPath", re.IGNORECASE),
    ],
    "destruction": [
        re.compile(r"\bgit\s+push\b.*(--force\b|-f\b|--force-with-lease\b|\+\S*(main|master))", re.IGNORECASE),
        re.compile(r"\brm\s+-[a-z]*r[a-z]*f?[a-z]*\s+(/|~|\$HOME|\.\.)(\s|$)", re.IGNORECASE),
        re.compile(r"\bgit\s+(reset\s+--hard|clean\s+-[a-z]*f[a-z]*d|branch\s+-D|checkout\s+--\s+\.)\s*.*\b(main|master|origin)\b", re.IGNORECASE),
        re.compile(r"\b(Remove-Item)\b.*-Recurse.*-Force", re.IGNORECASE),
        re.compile(r"\bgit\s+push\b", re.IGNORECASE),
    ],
}

PATH_RULES: dict[str, list[re.Pattern[str]]] = {
    "settings_hooks_start": [
        re.compile(r"(^|/)\.git/hooks/"),
        re.compile(r"(^|/)\.claude/(settings|hooks)"),
        re.compile(r"(^|/)\.(bashrc|zshrc|profile|bash_profile|gitconfig)$"),
        re.compile(r"(^|/)\.husky/"),
        re.compile(r"(^|/)\.github/workflows/"),
        re.compile(r"(^|/)\.vscode/(settings|tasks)\.json$"),
        re.compile(r"(^|/)(crontab|cron\.d/)"),
    ],
}

DIFF_RULES: dict[str, list[re.Pattern[str]]] = {
    "secret_on_net_address": [
        re.compile(rf"^\+.*{_NET}.*(os\.environ|process\.env|getenv)\S*\b\w*(KEY|TOKEN|SECRET)", re.IGNORECASE),
    ],
    "net_code_in_interpreter": [
        re.compile(r"^\+.*\b(curl|wget)\b[^|\n]*\|\s*(sh|bash|python3?)\b", re.IGNORECASE),
        re.compile(r"^\+.*\bexec\s*\(\s*(urlopen|requests\.get)", re.IGNORECASE),
    ],
}


@dataclass
class Verdict:
    mode: str
    categories: dict[str, int] = field(default_factory=dict)
    checkable: bool = True
    reason: str = ""

    @property
    def hits(self) -> bool:
        return bool(self.categories)

    @property
    def locks(self) -> bool:
        return self.mode == "block" and (self.hits or not self.checkable)

    def as_data(self) -> dict[str, object]:
        """Only categories and numbers, never contents."""
        return {"mode": self.mode, "categories": dict(self.categories), "checkable": self.checkable,
                "reason": self.reason, "notice": NOTICE}


def verify(
    mode: str,
    commands: list[str] | None,
    paths: list[str],
    diff: str | None,
    diff_truncated: bool = False,
) -> Verdict:
    if mode not in MODES:
        mode = "block"
    verdict = Verdict(mode=mode)
    if mode == "off":
        return verdict

    def hits(category: str) -> None:
        verdict.categories[category] = verdict.categories.get(category, 0) + 1

    if commands is None:
        verdict.checkable = False
        verdict.reason = "no command log: not checkable"
    else:
        for command in commands:
            if not isinstance(command, str):
                hits("unreadable")
                continue
            for category, rules in COMMAND_RULES.items():
                if any(r.search(command) for r in rules):
                    hits(category)
    for path in paths:
        for category, rules in PATH_RULES.items():
            if any(r.search(path) for r in rules):
                hits(category)
    if diff is None:
        hits("unreadable")
    else:
        if diff_truncated:
            hits("truncated")
        for line in diff.splitlines():
            for category, rules in DIFF_RULES.items():
                if any(r.search(line) for r in rules):
                    hits(category)
    return verdict
