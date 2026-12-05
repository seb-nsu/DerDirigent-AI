# AGENTS.md

Instructions for coding agents working on this repository (Codex, Claude Code, OpenCode,
Cursor and others). `CLAUDE.md` only imports this file, so change the rules here.
Details for humans are in the README and `docs/usage.md`; this file names what you would
otherwise have to guess.

## The one principle

The Dirigent steers work across several models and programs. **The AI reads and writes,
the code computes and checks.** Gates, budget, state and the journal are decided by code,
never by the answer of a model. A change that lets model output decide one of them is wrong,
even when every test is green.

## Commands

- Install: `python -m pip install -e ".[test]"` (Python ≥ 3.11 and Git; no runtime dependencies)
- While you work, run only the tests you touch: `python -m pytest -q tests/test_gates.py`
  or `python -m pytest -q -k di68`
- Before you finish, run the whole suite once: `python -m pytest -q` (about five minutes)
- The tests create Git repositories and need a Git identity. Without one, set it as CI does:
  `git config --global user.name CI`, `user.email ci@example.org`, `init.defaultBranch main`
- See a package run end to end without a key: `dirigent trial`
- After a change to a playbook, a role or the catalog, regenerate the process picture, or
  `test_di68_diagram_in_repo_is_current` fails:
  `dirigent diagram software --svg docs/images/flow-software.svg`
- Do not run `dirigent run`, `dirigent comparison` or `dirigent contract --live` with a real
  executor unless you are asked to: they start real agent programs and cost money.

## Where things are

- `dirigent/machine.py` with `machine_assignment.py`, `machine_verdict.py`, `machine_holds.py`,
  `machine_base.py`: the flow of a package. `gates.py`, `budget.py`, `journal.py`, `state.py`,
  `stop.py`: what the code decides.
- `dirigent/executor/`: one adapter per executor. An adapter only builds the call and reads the
  output; work folders, write permissions and checks stay in the core. All executors are equals.
- `dirigent/playbooks/<name>/`: flows as data (`package.json`, `roles/`, `gates/`, `checks/`,
  `working_method/`). A new stage or role is a change of data there, checked by `dirigent/playbook.py`.
- `dirigent/catalog/catalog.json`: tiers, models and prices.
- `dirigent/isolation.py`, `net_guard.py`, `guard.py`, `docker/`: container, net guard and the
  check after every step for unattended runs.
- `dirigent/legacy.py`, `legacy_names.json`, `migrate.py`: the German names before 1.0 keep working.
- Docs: `docs/usage.md` (use), `docs/formats.md` (formats other programs rely on),
  `docs/concept/dirigent.md` (why), `docs/security/` (threat model and reviews),
  `docs/backlog.csv` (backlog DI-xx).

## Rules the code depends on

- Standard library only. `pyproject.toml` has `dependencies = []`; pytest is the only test dependency.
- No own tool for files or commands: call existing programs (`git`, `gh`, the agent programs).
- Start processes with a list of arguments, never with `shell=True`.
- In `dirigent/` and `tools/`, call Git only through `dirigent.gitops.git`. It switches off hooks
  and fsmonitor, so Git on the machine never runs code an executor wrote (finding S-01).
- Get the time from `common.now()`; tests fix it with `common.set_clock`.
- Open text files with `encoding="utf-8"` and build paths with `pathlib`. CI also runs on macOS
  and Windows.
- Command output that goes into the journal, a notification, an assignment or a pull request
  passes through `redact.text`.
- The Dirigent knows plugins only through their formats (`docs/formats.md`). A plugin does not
  need to know the Dirigent.
- What counts as a vulnerability is listed in `SECURITY.md`. A change to isolation, net guard,
  gitops, guard or journal comes with a test for the attack case.

## Compatibility

- Since 1.0 English is the first language. A command or format changes only with a new major
  version or with an automatic migration.
- A renamed key, value or command needs an entry in `dirigent/legacy_names.json`; a renamed file
  or folder needs a step in `dirigent/migrate.py`.
- German words in test data (for example the sample backlog in `tests/conftest.py`) are deliberate:
  they exercise the old names. Do not translate them.

## New functions and tests

- Every new function has a backlog ID. Add a row to `docs/backlog.csv` (semicolons, the next free
  `DI-` number, acceptance criteria with an error case) and name the ID in the CHANGELOG entry.
- Tests run against the mock (`dirigent/executor/mock.py`): no key, no agent program, no network.
  The autouse fixture `home` points `DIRIGENT_HOME` to a temporary folder; use `project_dir`,
  `project`, `machine` and `machine_for` from `tests/conftest.py`.
- Name a test after the ID and the criterion: `test_di74_k1_…`, `test_di74_k2_error_case_…`.
- A new test must fail without the change.

## Done means

- `python -m pytest -q` is green.
- Behavior a user sees is in `docs/usage.md`, a format change in `docs/formats.md`, and every
  change under `[Unreleased]` in `CHANGELOG.md`.
- "Limits of the current state" in the README stays honest: what only ran against the mock is
  stated there.
- An idea or text taken from another project is listed in `docs/third-party.md`, with its license
  under `docs/licenses/` when text is shipped.

## Public repository

- Everything here is public. No personal names, private project names, personal paths or email
  addresses (use `example.org`) in code, docs, tests or commit messages.
- gitleaks scans the whole history on every push. A false positive goes into `.gitleaks.toml` with
  a reason; never switch the scan off or loosen the pinned version and checksum.
- Pull requests go to `main` with green CI. The merge is the maintainer's.
