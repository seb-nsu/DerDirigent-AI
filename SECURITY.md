# Security

## Reporting vulnerabilities

Please do not report security issues in a public issue, but privately via
**Security → Report a vulnerability** in this repository (GitHub Private Vulnerability
Reporting). Name the affected version or commit, steps to reproduce and what an
attacker gains with it. A first answer usually comes within a week.

## What counts as a vulnerability

The Dirigent lets programs and models work in your repositories. Above all it counts
as a vulnerability when an executor, or a text an executor reads:

- can bypass or change a gate, the budget, the state or the journal,
- can write files outside its working folder or in locked paths,
- can trigger an approval that only the human may give,
- can break out of the net guard or the isolation in the container,
- brings secrets from the environment into the journal, the handoff or a pull request.

Not a vulnerability in the sense of this page: what a model writes inside its allowed write
area. That is what review, acceptance and your approval are for.

## Supported versions

Security fixes are made for the latest state of the main branch.

## Own reviews

The threat model and the own reviews are under [`docs/security/`](docs/security/).
Every push runs through a scan for secrets (gitleaks).
