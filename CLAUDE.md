# Dirigent

Thin program that steers the flow from the idea to the review across several models and
programs: flow, state, gates and budget are fixed code; the work is done by existing
executors (Claude Code, other agents, models via API, the human). Python ≥ 3.11.

## Commands

- Install: `python -m pip install -e ".[test]"`
- Check: `python -m pytest -q`
- Usage: `docs/usage.md`

## Structure

- `dirigent/`: core (`machine.py` with `machine_assignment.py`, `machine_verdict.py`, `machine_holds.py`, `machine_base.py`; `control.py`, `budget.py`, `journal.py`, `stop.py` …)
- `dirigent/executor/`: connection per executor; `dirigent/playbooks/`: flows as data
- `dirigent/catalog/`: tiers and models; `docs/concept/`: concept; `docs/backlog.csv`: backlog DI-xx
- `dirigent/isolation.py` and `docker/`: container for unattended runs; `docs/security/`: own reviews
- `dirigent/legacy.py`, `dirigent/legacy_names.json`, `dirigent/migrate.py`: old German names keep working (DI-79)
- Project file of the projects: `.claude/workflow.json` (section `"dirigent"` for own values), `dirigent.json` only as a fallback

## Rules

- The AI reads and writes, the code computes and checks. Never leave gates, budget and state to an AI.
- The Dirigent knows plugins only through their formats (`docs/formats.md`); a plugin does not need to know the Dirigent.
- No own tool for files or commands: only call existing programs.
- New function: name a backlog ID, test against the mock, entry in `docs/backlog.csv`.
- Keep the limits of the state (README) honest: what only ran against the mock is stated there.
- Never call Git on the machine without `gitops.git`: it switches off hooks and fsmonitor (S-01).
- English first; a renamed key, command or file needs an entry in `legacy_names.json` or `migrate.py`.
