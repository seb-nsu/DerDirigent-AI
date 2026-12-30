# Changes

Format after [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versions after
[Semantic Versioning](https://semver.org/). From 1.0 on, commands and formats change only
with a new major version or with an automatic migration; format changes are always listed here.

## [Unreleased]

### Changed

- The total budget of an approval envelope is enforced (DI-17): `budget_total` covers all unattended runs under the same
  envelope. Total budget, daily budget and maximum duration are now checked before every step instead of only between two
  packages. Steps without known cost stop unattended work. An envelope whose limits are not numbers from 0 up is
  refused; only `budget_day` may be `null`. **Check your envelopes:** a small `budget_total` that had no effect until now
  stops the night run.
- The executor image uses Node 24 (long-term support until April 2028) instead of Node 22. Rebuild the image to use it.
- CI: every action is pinned to a full commit with the version as a comment; a test keeps it that way.
- CI uses fewer Actions minutes: one run per change, stale runs are cancelled, macOS and Windows
  only on main, weekly and on request.
- The ground rules of every assignment and the guardrails role name `AGENTS.md` next to
  `CLAUDE.md` as rules of the project, so Codex and OpenCode projects are covered too.
- The second review only runs with a model of the tier `strong` of another provider (DI-84, stage field `only_tier`). With a weaker
  one, which was admitted until now, it does not run and the Dirigent warns.

### New

- `AGENTS.md` with the rules for coding agents working on this repository; `CLAUDE.md` imports it.
- Review focus in the plan (DI-80): from planning level P2 on, the plan names the five inputs or failure modes that no
  task tests. The code checks the form of the plan, and the evidence gate requires a test for every case.
- Every task of a plan names what it gets and what it delivers with exact names (DI-81); the code compares the names and
  signatures between the tasks and with the project.
- Loop guard (DI-82): the same command with the same error for the third time ends the step and halts the package with
  the reason `loop`. Setting `loop_guard`; new optional field `calls` (fingerprints) in the journal.
- The second review checks blind (DI-83): stage field `independent`. Until now the notes of the first reviewers lay in the
  work folder, where an agent program could read them.
- The provider of the implementation is also recognized when the program reports a longer model name than the catalog
  has (`name-20261001`); before, a model of the same provider could then count as another family (DI-84).
- Lessons have a detection rule and an expiry date (DI-85): `dirigent lesson --detect` and `--expires`, setting
  `lessons.valid_days`, new optional fields `detect` and `expires` in `lessons.jsonl` (format stays 1). `dirigent retro` names
  expired lessons.
- Story and criteria from GitHub issues and the file names in the list of callers now stand in the data frame of the assignment;
  until now a hidden instruction there looked like part of the assignment. `dirigent issues` reports such passages (DI-86).
- Version check (DI-87): `python tools/version_check.py`. In the CI a pull request fails when a shipped file changed but the
  version did not rise. The version is now 1.2.0 (1.1.0 was never released).
- A pushed tag `v1.2.3` starts the build and creates a draft of the release (DI-88); steps in `docs/release.md`.
- `docs/backlog.csv` names per item the tests that prove its status, the real release and what is missing; a test checks
  that they exist. DI-17 is now `partly`: `budget_total` of the envelope is required but not enforced. New tests for
  planning level P4 (DI-30) and the causes of findings (DI-27), which had none.

## [1.0.0] – 2026-12-03

English is now the first language: commands, options, messages, file and folder names,
JSON keys, role texts and documentation. Older installations keep working (DI-79).

### Changed

- Commands and options in English, e.g. `dirigent approve` (was `freigeben`), `dirigent resume`
  (was `weiter`), `--decision`, `--missing`. The old German names are still accepted.
- Files and folders: `docs/flow/` (was `docs/ablauf/`), `journal.jsonl`, `state.json`, `lessons.jsonl`,
  in the home folder `projects.json`, `keys/journal.key`, `envelopes/` and more.
- JSON keys of the project file, the envelope, the backlog columns and the journal in English;
  old keys are translated when read, old journal events keep their hash chain.
- Playbooks `software`, `game`, `documentation` and `business_idea`; their files are `package.json`,
  `roles/`, `gates/`, `checks/`, `working_method/`, `strictness.json`, `intake.json`.
- The handoff is written in English to `<notes_dir>/handoff/` with `CURRENT.md`; with
  `"handoff": {"format": "de"}` (or when `uebergabe/` already exists) it is written with German labels
  to `uebergabe/` and `AKTUELL.md` as before.
- Model-facing texts in English: assignment, verdict format (`verdict`, `reasoning`, `findings` with
  `kind`, `severity`, `blocked`, `case`, `location`, `proposal`, `cause`). Answers with the old German
  keys are still understood.

- Knowledge graph JSON: edges use the keys `from`, `kind` and `to` (format 1, `docs/formats.md`).
- Security scan workflow is now `.github/workflows/security.yml`; issue templates `bug.yml` and `proposal.yml`.

### New

- `dirigent migrate`: moves old file and folder names automatically on first use (home folder and
  project), and `dirigent migrate --playbook FOLDER` converts a playbook of your own (DI-79).
- `LICENSE` file (MIT).

### Fixed

- Old stop files (`stopp/_alle.json`, `stopp/<project>.json`) still hold and are removed by `dirigent resume`.
- Old playbook names (`spiel`, `geschaeftsidee` …) load again; old values such as `"aus": true` are understood.
- The push of the package branch before the pull request now also runs without hooks and fsmonitor
  (security review S-01; until now only the other Git calls did).
- The shortcuts section of an implementer note is read under its English heading `## Shortcuts` as well.

## [0.1.0] – 2026-12-02

First public version (with German names; they are given below as of 1.0).

### New

- Core: flow, state as a journal with a hash chain, gates, budget per run and month,
  emergency stop, holds for the human (DI-01 to DI-48).
- Executors: Claude Code, Codex, OpenCode, model via API, human and the mock for tests.
- Playbooks `software`, `game`, `documentation` and `business_idea`; swarm, waves, mirror in
  GitHub Projects, overview in the browser, container with net guard.
- Options: switch stages, roles and capabilities on and off; optional roles
  accessibility, privacy and interfaces (DI-49, DI-57).
- Lessons in `docs/flow/lessons.jsonl` and own knowledge via `knowledge.command` (DI-50 to DI-52).
- Role import with checksum, capability `net` for Claude Code and Codex, traceability
  from criteria to tests, handoff after every run (DI-53 to DI-56).
- `dirigent trial` and `dirigent init` (DI-58, DI-59).
- Knowledge graph from journal and lessons: `dirigent knowledge`, page in the overview,
  selection of lessons also via neighbors in the graph (DI-61).
- Tracks `refactor` and `performance`, second review by another model family, more optional
  specialist roles, extra checks as evidence (DI-62 to DI-65).
- Ground rules in every assignment, packages of the release target first (DI-66); CI state on the pull request
  until the merge (DI-67); `dirigent diagram` (DI-68); `dirigent analyze` (DI-69).
- Red before green in the evidence gate (DI-70); signed journal and `dirigent journal-verify` (DI-71).
- Packages from GitHub issues with `dirigent issues` (DI-72); automatic redirect to a higher tier (DI-73); limits for tokens per run and package (DI-74); process image with Dirigent, models and concurrency (DI-75); several implementations with a choice in code (DI-76); `dirigent replay` replays a run from the journal against the mock (DI-77).
- Review roles to switch on: `documentation`, `ai-code`, `architecture`, `legacy` and `model_check` (DI-78); comparison run A-01/A-02 with real models in the README.

### Formats

- `.claude/workflow.json` version 1, `docs/backlog.csv` version 1, `lessons.jsonl` format 1,
  handoff version 1, knowledge graph format 1 (see `docs/formats.md`).
