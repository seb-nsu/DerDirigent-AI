# Usage

The Dirigent is a Python package without runtime dependencies (Python 3.11
or newer, Git). The core contains no language model: flow, state, gates and
budget are fixed code, executors do the work.

## Setup

To try it without a key and without cost:

```
pip install -e .
dirigent trial              # sample project in a folder of its own, run against the mock
```

`trial` creates a small project with Git, backlog and project file and runs one package
up to the hold where you confirm the acceptance. The Dirigent's own folder lies there too,
your registered projects stay untouched. At the end it shows the commands with which you
continue by hand.

For a project of your own:

```
pip install -e .            # or: pip install -e ".[test]" for the tests
dirigent init ~/code/demo   # creates .claude/workflow.json with a commented section "dirigent"
dirigent register demo ~/code/demo --budget-month 50   # without --budget-run, 10 USD per run applies
dirigent ready demo          # preflight check, starts nothing
dirigent plan demo P-001     # stages, roles, tiers, models, estimated cost
dirigent run demo P-001      # runs up to the next hold
dirigent approve demo P-001
```

Everything executors may not touch lies in the Dirigent's folder
(`DIRIGENT_HOME`, default `~/.dirigent`): project list, stop files, imprint
of the journal, budget reservations, approval envelopes, process book,
working folders (Git worktrees per package) and the store of the comparison runs.

In the project the Dirigent writes only `docs/flow/`: the journal
`journal.jsonl` with a hash chain, the `state.json` folded from it, evidence
and notes.

## Project file `.claude/workflow.json`

The same file that Claude Code plugins for flows can read; the keys are in
[`formats.md`](formats.md). For the check command and the gates it is always read from the main branch,
never from a working folder. If it is missing, the Dirigent still reads `dirigent.json`
in the root folder. All fields are optional except the check command.

What only the Dirigent needs differently goes in the section `"dirigent"` and takes precedence
over the general keys. Typical case: a plugin allows a check command
with `&&`, the Dirigent does not. Then a list for it goes there:

```json
{
  "check_command": "npm test && npm run lint",
  "dirigent": {"check_command": ["npm", "run", "verify"]}
}
```

All keys the Dirigent reads:

```json
{
  "name": "demo",
  "check_command": ["python", "-m", "pytest", "-q"],
  "playbook": "software",
  "main_branch": "main",
  "backlog": "docs/backlog.csv",
  "catalog": "catalog.json",
  "strictness": "light",
  "private": false,
  "timeout_seconds": 3600,
  "pull_request": {"open": true},
  "guard": {"mode": "signal"},
  "phases": {"acceptance": "claude-code-strong"},
  "locked_paths": ["infra/**"],
  "tier_choice": {"escalation_after_rounds": 2}
}
```

The check command is a list of arguments and runs without a shell. Chaining,
redirection and substitution are refused (DI-16). The complete list of keys
with versions is in [`formats.md`](formats.md).

## Options: switching stages, roles and capabilities on and off

In the section `"dirigent"` you switch off what you do not need, and on what only runs
when needed:

```json
"dirigent": {
  "phases": {"research": false},
  "roles": {"quality": false, "accessibility": true, "privacy": true},
  "capabilities": {"net": false}
}
```

- Required are gates, the acceptance, human holds and stages that send work back for
  rework. Switching them off gives an error when loading instead of a silent
  run without a check.
- Optional roles (`accessibility` after WCAG 2.2 AA, `privacy`, `interfaces`)
  only run when they are switched on. A typo in a role name halts and names
  the closest name.
- `net` gives roles that need it (such as the researcher) the web tools of the
  executor: with Claude Code `WebSearch` and `WebFetch`, with Codex the web search. If the
  main branch has a `.mcp.json`, these roles also get its servers.
- `dirigent options demo` shows what is on and off right now.

## Lessons and knowledge

What a run learns ends up in `docs/flow/lessons.jsonl` (format in
[`formats.md`](formats.md)). Retro, recurring findings and the human propose
lessons; only confirmed ones go into the assignment, chosen by the keywords
of the package.

```
dirigent lesson demo                              # state
dirigent lesson demo --new "Always store date values with a time zone" --detect "path:src/export/**" --detect "word:time zone"
dirigent lesson demo --confirm L-03               # also renews an expired lesson
dirigent lesson demo --discard V-02
dirigent lesson demo --question "date timezone"   # what an assignment on it would get
```

`"lessons": {"count": 3}` limits the number per assignment, `"off": true` switches them off.

**Detection rule.** `--detect path:PATTERN` hits when a file of the package matches (in its `area`, named in story or
criteria, or already changed), `--detect word:TEXT` when the text occurs in story or criteria. One hit is enough. A lesson with a
rule is chosen first when it hits and never otherwise; without a rule the keywords decide. Proposals from
recurring findings get a rule from the place of the findings.

**Expiry date.** A lesson applies for 180 days (`"lessons": {"valid_days": 90}` or `--expires 2027-06-30`), then it no longer goes
into assignments. `dirigent retro` names the expired ones: `--confirm` renews, `--discard` ends them. Lessons from
before this version have no date and do not expire until you confirm them again.

### Knowledge graph

From the journal and the lessons the code builds a graph on request: which lesson arose from
which finding, which files it concerns, which package changed which files
and in which assignments a lesson was used.

```
dirigent knowledge demo                    # the connections of each lesson
dirigent knowledge demo --format mermaid   # as a picture for Markdown
dirigent knowledge demo --format json      # for other tools (format in formats.md)
```

The project page of the overview shows the same table. When choosing for an assignment,
a lesson also counts if it concerns a file that the package changes, that lies in its
`area` or that is named in story and criteria; so a lesson without a matching
keyword finds its way too. `"lessons": {"graph": false}` switches this off. The graph is a
view, not a source: it is never stored and never built by a model. A code
or document graph (such as graphify) is connected through `knowledge.command`.
`dirigent retro demo` also proposes files where findings occurred several times.

Your own knowledge is connected through a command, for example a search in your own
knowledge collection:

```json
"knowledge": {"command": ["python", "tools/search.py"], "chars": 4000}
```

The command gets the keywords of the package as arguments; its output goes into the
assignment as data (not as an instruction). If it fails, the assignment runs without it.

## Handoff

After every package run the Dirigent writes `docs/handoff/<date>-dirigent-<package>.md`
and the pointer `docs/handoff/CURRENT.md`: snapshot, check command, changed files, evidence,
decisions, closing and next step. A fresh session thus finds the state of a nightly run
in the morning. Switch it off with `"handoff": {"off": true}`; `"handoff": {"format": "de"}`
writes German labels for the German session plugin (see [`formats.md`](formats.md)).

## Verifying the journal

Besides the hash of the chain, every event carries an HMAC signature. The key lies in the
Dirigent's home folder (`~/.dirigent/keys/journal.key`, readable only by you; on Windows only the user profile protects it).
`dirigent journal-verify demo` checks chain and signatures and names events that were
changed outside the Dirigent. Older events without a signature are counted,
not rated as errors. The signature protects against everyone who can write the project
but cannot read the home folder, such as executors in a container. An executor without a
container runs with your home folder and could read the key.

## Analyzing a run

`dirigent analyze demo P-001` shows how a package ran: a timeline with the
number of every event in the journal, duration per stage, cost, failures, ways back
with their cause (such as “evidence red: check_command” or “verdict review”) and findings by
cause. `--json` gives the same in machine-readable form. It is computed only from the
journal, without a model.

## Replaying a run

`dirigent replay demo P-001` builds a script for the mock from the journal:
the files of every step from its commit, verdicts and findings from the analysis,
failures of the executors as a status. Then the package runs in a copy of the
repository with a home folder of its own, without a model, without a remote and without notification.
It compares the path up to the first hold; on a difference the command names
the first divergent entry and ends with return code 1. After a
change to the Dirigent or to the playbook this shows whether a recorded run still takes the same
path. The command does not replay approvals; discarded steps come back without
files. `--folder` sets where the copy and the journal stay.

## Traceability

With `"traceability": {"required": true}` the evidence gate only lets a package through when
there is a test for every criterion K1 to Kn that names the package ID and the criterion, for example
`test_p001_k2_error_case`.

## Several implementations (best-of-N)

```json
"variants": {"count": 2, "from_risk": "high"}
```

For packages from this risk on, the stage `implementation` creates several variants from the same
snapshot, each with a different model from the catalog. The check command runs for each
variant. The choice is made in the code, without a model: green before red, then the smallest diff,
then the earlier variant. The others are kept under `refs/dirigent/variants/<package>/V<n>`;
review, acceptance and pull request name them. If the catalog has no further
model, there are fewer variants. Rework runs with one
implementation again. Every variant costs a full step.

## Red before green

When the check command is green, the evidence gate puts the test files of the stage `tests` on the
snapshot before the package and runs the check command there once more. There it must be red
(evidence `red_before_green`). If the tests are already green without the implementation, they prove
nothing new, and the package goes back to the tests. Switch it off with
`"red_before_green": false`. It does not apply to packages on the tracks `refactor` and `performance`.

## Tracks refactor and performance

The column `track` in the backlog changes what the evidence gate requires:

- `refactor`: the behavior stays the same. The tests capture today's behavior and
  must already be green on the old snapshot (evidence `characterization`). If the implementer changes
  them afterwards, the package goes back.
- `performance`: the `measure_command` runs on the old and the new snapshot `measurement.runs` times each
  (default 5). The package only passes if the median is better and the gain is larger than
  the spread (evidence `measurement`). If the `measure_command` is missing, the preflight check halts.

## Second review by another model family

`"roles": {"second_reviewer": true}` switches on the stage `second_review` before the acceptance.
It takes a model of a different provider (`provider` in the catalog) than the
implementation. If the catalog has none, the preflight check halts.

Only a model of the tier `strong` is admitted (`"only_tier": "strong"` in the stage). If the catalog knows only weaker
models of other providers, the second review does not run; the preflight check, the hold before your
confirmation and the pull request warn about it. A fixed `model` or `tier` in `phases` does not change this:
the tier in the catalog counts, and you assign it. If the program reports another model than an admitted one,
the package halts. The reason: in a study ([arXiv 2610.01471](https://arxiv.org/abs/2610.01471)) a weaker foreign
reviewer scored no higher than a fresh check by the same model. The study could not separate
whether the difference comes from the other provider or from the strength of the model.

The second reviewer checks blind (`"independent": true` in the stage): its assignment names neither verdict nor findings of
the first review, and during the stage the notes of all other steps lie outside the work folder. The
current journal is outside it as well. In a container the reviewer cannot reach them; without a container an
agent program could still open them by their full path.

Further optional specialist roles in the review: `frontend`, `performance`, `operations`, `devops`,
`database`, `incident`, `data` and `payments`.

Also available: `documentation` (README, manual and CHANGELOG still match the code),
`ai-code` (typical errors of code from models: invented interfaces, placeholders,
swallowed errors, secrets), `architecture` (a second way, new dependencies,
decisions that are hard to reverse), `legacy` (grown code, especially on the track
`refactor`) and `model_check` (projects that use models or prompts themselves).
Switch them on, for example, with `"roles": {"documentation": true, "ai-code": true}`.

## Extra checks

Further commands, such as a backlog check or an accessibility test, run after the
green check command and end up as evidence with an output file of their own:

```json
"extra_checks": [
  {"name": "a11y", "command": ["npx", "pa11y-ci"], "blocked": true},
  {"name": "backlog-check", "command": ["python", "tools/backlog_check.py"]}
]
```

A mutation test checks whether the tests notice errors in the code at all. It fits as
an extra check, because it runs long and usually should only give a hint:

```json
"extra_checks": [
  {"name": "mutation", "command": ["mutmut", "run", "--paths-to-mutate", "src/"], "timeout_seconds": 1800},
  {"name": "mutation-js", "command": ["npx", "stryker", "run", "--incremental"]}
]
```

Without its own `timeout_seconds` the time limit per step applies. For large projects
it pays to limit the mutation test to the changed files.

Without `blocked` a red result is a hint to the reviewers in the review; with
`blocked` the package goes back to the implementation. If the program is missing, the evidence
says “not checked”.

## Taking over role texts from a plugin

Roles in the playbook can carry `"source": "agents/<role>.md"`. `dirigent
roles-import <plugin-folder>` generates `roles/<role>/perspective.md` from it with the
SHA-256 of the source; `--verify` only reports where the source has changed since.
Such perspectives from agency-agents (MIT, license under
`docs/licenses/agency-agents.txt`) are included.

A matching source is the public
[Claude Workflow Plugin](https://github.com/seb-nsu/Claude-Workflow-Plugin):

```bash
git clone https://github.com/seb-nsu/Claude-Workflow-Plugin ../workflow-plugin
dirigent roles-import ../workflow-plugin
dirigent roles-import ../workflow-plugin --verify
```

## Backlog

`docs/backlog.csv` with semicolons or a JSON list. Columns: `id`, `story`,
`acceptance_criteria` (separated by `;` or a line break), `size`
(small/medium/large), `risk` (low/medium/high), `target` (yes/no, part of the
release target), `depends`, `status`, `slices`, `planning` (P0 to P4, default P1)
and `area` (path patterns in which the package may work). The order of the file
is the order by value. The intake gate of the playbook `software`
requires at least one criterion with an error case. The full format is in
[`formats.md`](formats.md).

### Packages from GitHub issues

```bash
dirigent issues my-project --repo owner/name --label dirigent
```

reads open issues with the label through `gh` and keeps them in the home folder. After that
the Dirigent takes them like backlog rows, with the id `GH-<number>`. Criteria
are a list under a heading “Acceptance criteria” or “Criteria”, otherwise lines
`K1: …`. Labels `size:small`, `risk:high`, `track:refactor`, `planning:P2` and
`target` set the fields of the same name. The intake gate
applies as for the backlog; the command says for each issue whether it is ready to start. If the same
id is already in the backlog, the row in the backlog applies. The pull request only names the issue
as a reference and does not close it.

An issue is foreign text, and its author can change it later. In the assignments story and criteria from issues
stand in the data frame like diff and notes, and the command reports passages that address a checker or the
rules (`GH-12: text addresses a checker …`). Read an issue before you give it the label: it still says what is built.

## Catalog and tiers

The catalog (`dirigent/catalog/catalog.json` or the path from `catalog`)
assigns executor, model, tier (cheap/standard/strong), prices
and allowed projects to every entry. The tier of a stage follows from the
base value of the playbook, size and risk of the package and the
failures (escalation after two rounds). The acceptance never runs on the model
of the implementation. Prices in the bundled catalog are empty: costs then count
as unknown until you enter prices.

Executors: `claude-code`, `opencode`, `codex`, `model-api` (Anthropic or
OpenAI compatible), `script`, `tool`, `human` and the `mock` for tests.

`claude-code` loads only the project's settings (`--setting-sources project`,
`--strict-mcp-config`): your global plugins, hooks, MCP servers and
`~/.claude/CLAUDE.md` do not apply in a stage, on the machine as little as in the container (DI-42).

## Playbooks

Four are included, chosen with `playbook` in `.claude/workflow.json`:

- `software`: tests first, implementation, evidence gate, review (guardrails, security,
  quality), acceptance, pull request, your confirmation, your merge.
- `game`: like `software`, but with game roles in the review
  (game designer, gameplay scripter, level designer, narrative designer,
  technical artist) and a hold **playtest** after the acceptance: whether it feels
  right is decided by you, not by a model.
- `documentation`: writing (only documentation paths), evidence gate (for example `mkdocs build --strict`
  as the check command), review for facts, clarity and guardrails, acceptance. The
  intake gate requires that a criterion names the reader.
- `business_idea`: checks an idea before money flows. Sharpening (only `docs/idea/`),
  a review round from three angles (offer, advantage, product), competition (from P2),
  a panel of simulated buyers (swarm), the verdict of the numbers by the code
  (`profitable`, `not_yet`, `incomplete`), acceptance and at the end your
  **real test** with real people. The intake gate requires that a criterion
  names the customer. The verdict is computed by `dirigent/playbooks/business_idea/tools/business.py` from
  `docs/idea/numbers.json`; it also runs on its own: `python dirigent/playbooks/business_idea/tools/business.py numbers.json`.

`dirigent diagram software` prints the process image of a playbook as Mermaid,
`dirigent diagram software --svg flow.svg` writes it as SVG. The image comes only from
`package.json`: shape by stage type, optional roles with ○, ways back of the gates dashed.

Unknown fields in `package.json` or a gate are an error with a proposal
(“`parralel` (meant: `parallel`?)”). Fields that only describe (`kind` of a
stage, `capabilities` of a role) are named by `dirigent ready`.

### Planning dial

The column `planning` in the backlog says how much planning a package gets. A
stage with `"planning_from": "P2"` only runs for packages from this level on. In the playbook
`software`: P2 researches and writes a plan under `docs/planning/`, P3 has
the plan cross-checked, P4 additionally has a blind draft written without knowledge of the
plan and compares both. Default is P1: no planning stages.

The plan `docs/planning/<package>-plan.md` has a section `## Review focus` (or `## Prüffokus`): the five
inputs or failure modes that no task tests and that would most likely hit a user, one line each
(`- F1: empty file -> message, exit code 0`). If there are fewer, a line `- Fewer: <reason>` says why. The code
checks the form; if something is missing, the stage starts again, at most three times. Afterwards the
evidence gate looks for a test per case that names package and case, for example `test_p001_f1_empty_file`
(evidence `review_focus`); if one is missing, the package goes back to the tests. The code checks that
the test exists, not whether it is a good one; that stays with the review.

Every task of the plan names what it gets and what it delivers, with exact names in backticks:

```
### Task 2: import
- Gets: `read_rows(path: Path) -> list[Row]`
- Delivers: `import_file(path: Path) -> int`
```

(`### Aufgabe`, `Bekommt` and `Liefert` work too.) The code compares them: a name a task gets must come from an
earlier task, with the same signature, or already exist in the project. For existing names it only looks for the
word in the tracked files.

### Acceptance along the user path

A stage with `"user_path": true` may run commands to use the result
the way a user would. What this creates in the working folder is discarded by
the Dirigent; locked paths remain a violation. In the playbook `software` this applies to
the acceptance.

### Verdict “incomplete” and partial result

If a reviewer lacks information, it answers with the verdict `incomplete` and a
list `missing`. That does not count as a round; the package waits until you
add the information and approve. Findings carry a `cause` (`context`: the assignment lacked
something, `verdict`: the work was wrong) and can be of the kind `deviation`
(the result is no longer what was ordered). The daily report counts the causes.

If a package cannot be delivered completely, you close it honestly:
`dirigent approve demo P-001 --decision partial --missing "K2 not evidenced"`.
The Dirigent writes `docs/flow/partial_results/P-001.md` (ordered, delivered,
not delivered and why) and proposes a follow-up package for every missing point.

### Swarm

A stage of the type `swarm` asks the same question to many personas, such as
simulated buyers:

```json
{"name": "panel", "type": "swarm", "roles": ["buyer"], "personas": "docs/idea/personas.json",
 "count": 20, "seed": 1, "parallel": true, "question": "Would you buy?",
 "fields": {"buys": "yes_no", "max_price": "numeric", "objection": "text"},
 "threshold": {"field": "buys", "share_at_least": 0.2}, "way_back": "sharpen",
 "result": "docs/idea/panel.json"}
```

The code hands out the personas with a fixed seed, checks every answer and counts
them; a broken answer counts as missing. Report and count are under
`docs/flow/swarm/`, with `result` also in the working folder. If the
count misses the threshold, the package takes the `way_back`. Simulated personas find
objections; they are not customers.

A stage of the type `script` with `way_back` becomes a verdict: return code 0 means
continue, anything else takes the way back. In the command, `{python}` stands for the
interpreter of the Dirigent and `{dirigent}` for its folder.

### Waves

`dirigent wave demo --packages 3` starts several packages that are ready to start at the same time, each
as its own `dirigent run`. A wave only takes packages with an `area` whose
areas do not overlap (roughly compared by the fixed beginning of each
pattern). If a step changes something outside the package's area, it is discarded.
Every run has its own run budget; the month budget applies to all.

A playbook of your own is a folder with `package.json`, role texts, gates and
`strictness.json`; the core stays unchanged. A stage of the type `human` with its
own `hold` halts until you approve it.

Review roles of a stage with `"parallel": true` run at the same time (at most
`parallel` from `.claude/workflow.json`, default 3; unattended at most `parallel` of the
envelope). Only the executors work at the same time, journal and analysis stay
in order. If a first attempt fails, the role then runs as usual through
attempts and replacement.

## Holds and states

A package is `integrated`, `done`, `accepted`, `shipped` or
`published`. Independently of that it can wait for you (approval of a
tool, three rounds reached, confirm the acceptance, merge, budget, emergency stop,
executor not evidenced, reviewer needs information, real test).

**Usage limits.** If an executor reports a used-up quota (“usage
limit reached”, HTTP 429), that is not a failure: no attempt used up, no
escalation of the tier. The catalog switches to another executor; if none
has quota left, the package waits with the reason `usage_limit` and continues by itself after the
reset with the next `dirigent run` or nightly run.
`dirigent approve demo P-001 --decision lift` lifts the remembered limits.

**Loop guard.** If the same command fails with the same error for the third time, the package halts with the
reason `loop` and names command and error. “The same” means: the whole output matches, apart from durations,
times, addresses and temporary folders; another value in an assertion is another error. If the command
succeeds in between, or you approve, the count starts again. With `claude-code`, `codex` and `opencode` the Dirigent
reads along and ends the program right away; it counts per role across attempts and rounds. The evidence gate counts the
same way: a check command that is red three times with the same output halts before a further round. After your
approval the next round counts as usual, so the escalation to a higher tier still applies.
`"loop_guard": {"count": 4}` changes the number (at least 2), `{"off": true}` switches it off.

**Notification.** In `$DIRIGENT_HOME/notification.json` (not in the project):

```json
{"kind": "ntfy", "url": "https://ntfy.sh/my-topic", "token_environment": "NTFY_TOKEN",
 "reminder": {"after_hours": 24, "at_most_hours": 168}}
```

or `{"kind": "webhook", "url": "https://…", "header_environment": {"Authorization": "WEBHOOK_AUTH"}}`.
Every new hold sends a message; if it waits longer than
`after_hours`, a reminder, then at double the interval up to at most
`at_most_hours`. The nightly run reminds by itself, otherwise `dirigent remind`.
A project with `"private": true` only sends package and reason;
`"notification": {"off": true}` switches it off. Only https is allowed (except
localhost). Credentials are redacted before journal, evidence and messages.
`dirigent status` shows all projects, `dirigent
board demo` writes the overview with three blocks as HTML, `dirigent report
demo` the daily report.

## Unattended runs

`dirigent run demo --unattended` only starts with an approval envelope in
`$DIRIGENT_HOME/envelopes/demo.json` (example in `dirigent/envelope.py`). An
assignment outside the envelope waits for you with a question.

Three limits of the envelope are checked before every step, also in the middle of a package:

- `budget_total`: cost of all unattended runs under this envelope, over all nights. Every
  change of the file is a new approval; the total then counts from zero.
- `budget_day`: cost of all steps of the project on one day (UTC), attended ones included.
  `null` means no daily limit.
- `max_duration_minutes`: duration of one unattended run, or of a whole night.

If a limit is reached, the estimate for the next step does not fit or a step had no known cost, the
package waits with the reason `budget`. A step that already works may finish, so the
actual cost can be above the limit by the part a step costs more than estimated.

The envelope must name `isolation` (DI-37). A worktree only separates files;
otherwise the network, the keys and the rest of the machine would be reachable for the executor.

```json
"isolation": {"kind": "docker", "image": "dirigent-executor:1",
              "net": "bridge", "check_command_net": "none",
              "storage": "4g", "processes": 512}
```

- Executor and check command run in a container. Only the
  worktree is mounted, as `/work`. The file system of the image is read-only,
  `HOME` lies in the volatile `/tmp`.
- The hardening is fixed: `--cap-drop=ALL`, `no-new-privileges` and limits for
  processes and memory.
- Keys only go in by name (`-e NAME`), never as a value on the command
  line.
- The check command runs without network.
- When the time runs out, the container is removed.
- Build the image:
  `docker build -t dirigent-executor:1 -f docker/Dockerfile .`
  The preflight check reports a missing image or a Docker service that is not running
  as an obstacle.
- Sign-in in the container only through `ANTHROPIC_API_KEY` or
  `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`). The folder `~/.claude`
  of the machine is never mounted.
- Enforce net targets (DI-41): enter `"net_guard": "dirigent-watch"` in
  `isolation` and run `dirigent net demo` once. This creates the
  internal network `dirigent-watch-net` without a way out and starts the
  proxy container `dirigent-watch`, which only lets the `net_targets` of the envelope through
  (`host`, `*.domain` or `host:port`, otherwise port 443). For Claude Code
  `"net_targets": ["api.anthropic.com", "statsig.anthropic.com"]` is usually enough.
  Rejected targets are in the journal as `net_rejected` after every step.
  After a change of the `net_targets`, run the command again. Without a
  net guard the preflight check warns, because the executor reaches every target with `bridge`.
  So far only tested against a Docker stand-in.
- Not covered:
  - On Windows there is no Git in the container. On Linux and macOS Git is
    read-only.
  - Commits are still made by the Dirigent on the machine.
- Without a container only with a reason:
  `{"kind": "none", "reasoning": "mock only, no network"}`. The preflight check
  shows it as a warning.

The guard checks the commands and the diff of every step (`guard.mode`: `signal` or `block`;
`dirigent guard-trial demo` shows beforehand what would have been blocked).

## Overview with buttons

`dirigent overview` starts the overview on `http://127.0.0.1:8765/` and opens
it in the browser (`--not-open` leaves that out, `--port` chooses another port).
The start page shows the three questions per project with buttons for approve, stop and
resume. “Control and settings →” leads to a page per project with:

- preflight check (with or without the check command), plan for the next package, daily report;
- “Start run”: runs in the background up to the next hold (log in
  `$DIRIGENT_HOME/overview-runs/`), locked while the emergency stop is active;
- changing the budget per run and per month;
- the settings from `.claude/workflow.json` to read (they are changed there).

“Register a project” in the header registers a new project. `dirigent board --serve`
starts the same page without a browser. The page is only reachable on this
machine; every action needs a token that is generated at random at the start,
and foreign hosts or origins are refused. Without `--serve`,
`dirigent board` writes a file without buttons, as before.

## Nightly runs

```
dirigent schedule --time 02:00              # shows the entry
dirigent schedule --time 02:00 --setup      # enters it in cron or the Windows Task Scheduler
dirigent schedule --remove
dirigent night                              # what the scheduler calls
```

`dirigent night` runs per project only with an approval envelope, skips projects with an
emergency stop and starts at most `schedule.packages` packages (default 3), as long as
the maximum duration, the total budget and the daily budget of the envelope suffice. In the morning the daily report is in
`docs/flow/reports/<date>.md` and the overview `board.html` in the Dirigent's
folder. With `"schedule": {"mirroring": true}` the state is then mirrored into the GitHub project,
with `"schedule": {"off": true}` a project stays untouched at night.

## Emergency stop

`dirigent stop demo` (or `--all`) halts running executors and writes
a stop file that holds across restarts. It is lifted only with
`dirigent resume`, never by a scheduled run.

## Comparisons and contract tests

```
dirigent comparison --a "executor=claude-code,model=sonnet" --b "executor=opencode,model=..." --yes
dirigent contract            # matrix against reproduced programs, without network
dirigent contract --live     # against the installed programs
```

The comparison fixes the decision rule in advance, writes the report
to `$DIRIGENT_HOME/comparisons/` and reuses results with the same
fingerprint. The live contract test needs
`$DIRIGENT_HOME/contract.json` with set program versions, a cost cap
and allowed environment variables:

```json
{"versions": {"claude-code": "2.1"}, "cost_cap": 1.0, "environment": ["ANTHROPIC_API_KEY"]}
```

## GitHub

`dirigent mirror demo --owner example-org --number 1 --repo example-org/demo` shows
what would be created in the GitHub project; with `--execute` it is written through `gh`.
The journal stays the source, the project is only a mirror.
Owner, number and repository can also be under `mirror` in `.claude/workflow.json`.

Until the merge the Dirigent reads the state of the checks on the pull request through
`gh pr checks`. It appears in the hold “waits for your merge” and in `dirigent
status`; if the CI turns red, `dirigent status` (and the notification) reports it once.
The merge is still yours.

Approvals by click: create a single-select field `Approval` with the
option `approved` in the GitHub project and switch on reading back:

```json
"mirror": {"owner": "example-org", "number": 1, "repo": "example-org/demo",
           "read_back": true, "approvers": ["your-account"], "reasons": ["acceptance_confirm"]}
```

`dirigent mirror demo --read-back` (and every nightly run) takes over a click only
if the package waits for one of the `reasons`, the click is newer than the hold
and comes from an account in `approvers`. After that the field is cleared. In addition
a click from the account with which `gh` is signed in on this machine is refused,
because executors run with the same home folder and could click with it themselves. If you
are signed in on the machine with your own account, click with a second
account, or switch the rule off deliberately with `"foreign_account": false`.
