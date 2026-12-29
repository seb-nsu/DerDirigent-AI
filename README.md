# Dirigent

A thin program that steers the flow from the idea to the review across several
models and programs. It keeps flow, state, gates and budget in fixed code and
lets existing programs do the work: Claude Code, Codex, OpenCode, a model via an
API, or you yourself. No executor is preferred; every stage and every role can
use a different model.

Principle: **the AI reads and writes, the code computes and checks.** Whether a test
is green, whether the budget is enough and whether a package may move on is never
decided by a model.

## Try it in two minutes

```
pip install -e .
dirigent trial
```

`trial` creates a sample project in a folder of its own and runs one package against
the built-in mock: tests first, implementation, evidence gate with a real
check command, review, acceptance, up to the hold where you confirm. No key,
no cost, your other projects stay untouched.

For a project of your own:

```
dirigent init ~/code/my-project       # .claude/workflow.json with commented options
dirigent register my-project ~/code/my-project --budget-month 50
dirigent ready my-project             # preflight check
dirigent plan my-project P-001        # stages, roles, models, estimated cost
dirigent run my-project P-001
dirigent overview                     # overview in the browser
```

Python 3.11 or newer and Git are required; there are no runtime dependencies.

## How a package runs

```mermaid
flowchart LR
  B[("Backlog<br/>P-001 …")] --> IG{{"Intake gate<br/>code"}}
  IG --> V
  subgraph V["Preparation by planning level P0–P4 (can be switched off)"]
    direction TB
    R["Research<br/>researcher 🌐"] --> PC["Plan cross-check<br/>cross-checker"]
    PC --> BD["Blind draft<br/>designer"] --> DC["Draft comparison<br/>cross-checker"]
  end
  V --> T["Tests<br/>test author"]
  T --> U["Implementation<br/>implementer"]
  U --> EG{{"Evidence gate<br/>check command, traceability"}}
  EG -- red --> U
  EG -- green --> RV
  subgraph RV["Review: all roles at the same time, each role its own model"]
    direction LR
    L["Guardrails<br/><i>e.g. model A</i>"]
    S["Security<br/><i>e.g. model B</i>"]
    Q["Quality<br/><i>e.g. model C</i>"]
    AC["Accessibility ○<br/>and 15 more ○"]
  end
  RV -- finding --> U
  RV --> SR["Second review ○<br/>other model family"]
  SR --> A["Acceptance<br/>reality checker<br/>other model than the implementation"]
  SR -- finding --> U
  A -- incomplete --> U
  A --> PR["Pull request<br/>code"]
  PR --> M(["You: confirm and merge"])

  W[("Lessons and knowledge")] -. as data in the assignment .-> T & U & RV
  M -. handoff, retro .-> W

  classDef code fill:#e8f0fe,stroke:#4a6fa5;
  classDef human fill:#fff4d6,stroke:#b8860b;
  class IG,EG,PR code;
  class M human;
```

The whole playbook with all roles and ways back is shown in
[`docs/images/flow-software.svg`](docs/images/flow-software.svg).

Hexagon: gate in the code. Rounded: you. ○ optional role, switch it on in the project file.
🌐 role with the capability `net`. Behind every box with a role there can be a different executor
and a different model; `dirigent plan` shows which. The roles in the review run
side by side at the same time (at most `parallel`, default 3), each as its own step.
`dirigent diagram` draws this picture for every playbook from `package.json`.

- **Playbooks** describe stages and roles as data: `software`, `game`,
  `documentation`, `business_idea` or one of your own.
- **Gates** are code: intake gate (criteria with an error case), evidence gate (check command
  green, new tests red without the implementation, on request every criterion with a test), holds for you.
- **Options**: you switch stages, roles and capabilities on and off in the project file;
  required stages cannot be switched off.
- **Lessons and knowledge graph**: you confirm what a run learns; confirmed lessons
  go into future assignments. `dirigent knowledge` shows which lesson arose from which finding,
  which files it concerns and where it was used.
- **Handoff**: after every run the state is available as a file that a fresh
  session reads in the morning.
- **Budget, stop and isolation**: budget per run and month, emergency stop, container with
  a net guard for unattended runs.

## Documentation

- Usage: [`docs/usage.md`](docs/usage.md)
- Formats (project file, backlog, lessons, handoff): [`docs/formats.md`](docs/formats.md)
- Concept: [`docs/concept/dirigent.md`](docs/concept/dirigent.md)
- Backlog: [`docs/backlog.csv`](docs/backlog.csv)
- Adopted ideas and licenses: [`docs/third-party.md`](docs/third-party.md)
- Related: the [Claude Workflow Plugin](https://github.com/seb-nsu/Claude-Workflow-Plugin) organizes
  the same work in a single Claude Code session; the Dirigent reads its project file and handoff
  and can take over its role texts (`dirigent roles-import`).
- Releasing a version: [`docs/release.md`](docs/release.md)
- Rules for coding agents working on this repository (Codex, Claude Code, OpenCode, Cursor): [`AGENTS.md`](AGENTS.md)
- Security: [`SECURITY.md`](SECURITY.md), changes: [`CHANGELOG.md`](CHANGELOG.md)

### Names before version 1.0

Until version 1.0 commands, keys, files and playbooks had German names (`dirigent lauf`,
`"pruefbefehl"`, `docs/ablauf/`, playbook `spiel` …). They keep working: the old commands are
aliases, old keys and values are translated when read, and `dirigent migrate` renames the files
of a project once (see [`CHANGELOG.md`](CHANGELOG.md)).

## State

The core and the backlog items DI-01 to DI-88 are implemented and tested against the mock
(`python -m pytest`); DI-12, DI-15 and DI-17 only partly. For every item
`docs/backlog.csv` names the tests that prove its status (`evidence`) and what is still missing (`gap`). Ideas from openrig
(Apache-2.0), founder-skill (MIT) and the security-audit skill (MIT) are rewritten
in our own words; role perspectives from agency-agents (MIT) are included with their license.

### Comparison run with real models

On 2026-12-02 the two comparison tasks of the playbook `software` each ran once with
Claude Code (`dirigent comparison`, result in
[`docs/comparisons/V20261202T210630Z.json`](docs/comparisons/V20261202T210630Z.json)):

| Task | A: Haiku, acceptance Sonnet | B: Sonnet, acceptance Opus |
| --- | --- | --- |
| A-01 new function with an error case | passed, 0 rounds, 6 findings (4 risk, 2 test missing), 0.11 USD, 131 s | passed, 0 rounds, 2 findings (risk), 0.41 USD, 58 s |
| A-02 extend an existing function | passed, 0 rounds, no findings, 0.09 USD, 75 s | passed, 0 rounds, no findings, 0.42 USD, 62 s |

Both sides pass both tasks without a way back; by the rule fixed in advance, A wins
on cost, at about a quarter of the cost of B. The tasks are small and ran only
once; that is not enough for a statement about larger packages. The run happened before
the rename to English names (version 1.0).

## Limits of the current state

- Options, lessons, knowledge, knowledge graph, handoff, traceability and role import (DI-49 to DI-61)
  have only run against the mock.
- Tracks, second review, new specialist roles and extra checks (DI-62 to DI-65) have only run against the mock.
- The CI state on the pull request (DI-67) is only tested against a reproduced answer of `gh pr checks`.
- Issues as packages (DI-72) are only tested against a reproduced answer of `gh issue list`; redirect, token limits,
  best-of-N and replay (DI-73, DI-74, DI-76, DI-77) only against the mock; replay ends at the first hold.
- The loop guard (DI-82) is only checked against reproduced outputs of Claude Code, Codex and OpenCode, not in a run with a real
  program; whether test authors with real models trigger it too early is open.
- The plan with review focus and tasks (DI-80, DI-81) has only run against the mock.
- The second review with a strong foreign model and hidden notes (DI-83, DI-84) has only run against the mock.
- Lessons with a detection rule and an expiry date (DI-85) have only run against the mock. That hidden instructions stay inside the
  data frame (DI-86) is tested against the mock; whether a real model ignores them there is not measured.
- The release workflow and the version check in the CI (DI-87, DI-88) have not run on GitHub yet; their commands ran locally.
- `net` with Codex (`tools.web_search`) is not checked against a real Codex.
- With real executors only Claude Code (Haiku, Sonnet, Opus) has run so far, with the playbook `software`:
  a trial run and the comparison tasks A-01 and A-02 once each, each up to the hold of the acceptance
  (see the comparison run above), all before the rename to English names. The English role texts and
  assignments of version 1.0 have run with real models only in one trial run on 2026-12-03 (Haiku, acceptance
  Sonnet, about 0.11 USD), up to the hold of the acceptance. The formats of
  OpenCode and Codex are only checked against reproductions.
- The playbooks `game`, `documentation` and `business_idea` have only run against the mock.
- The migration of old German names (DI-79) is only tested against the mock and sample files.
- Notification only through ntfy or a webhook, not by mail; delivery is only tested against a stand-in.
- The detection of usage limits relies on published message texts and is not checked against real limits.
- Reading clicks back from GitHub Projects is only tested against a reproduced `gh` answer.
- Whether a finding blocks is decided by the reviewer's proposal and the strictness, not by the reality checker.
- The net guard (DI-41) is only tested against a reproduced `docker` command and local connections,
  not in a real Docker network.
- The token savings in review and acceptance (DI-44 to DI-47) have only run against the mock;
  whether the check quality stays the same with real models only a comparison run will show.
- The isolation of `claude -p` (DI-42) and reading cache tokens (DI-43) are checked against reproductions of the
  output; Codex and OpenCode run without a matching isolation.

## License

MIT, see [`LICENSE`](LICENSE).
