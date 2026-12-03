# Concept: Dirigent

State: 2026-12-02

How the Dirigent is built today and how it works. What is implemented is in
[`../backlog.csv`](../backlog.csv); usage in [`../usage.md`](../usage.md), the
shared file formats in [`../formats.md`](../formats.md). The column “Today” below describes
the work with a Claude Code plugin that brings roles and team skills, without the Dirigent.

## What the Dirigent takes over

The Dirigent is a small program outside of Claude Code that keeps the flow and distributes work. It does not work on the code itself and makes no judgments about content.

| Task | Today | With the Dirigent |
| --- | --- | --- |
| Flow | You know which phase is next | Flow as data; the Dirigent knows the next step per project |
| State | spread over notes folders | one state file and one journal per project in the repository |
| Choosing executors | the team lead reads the plan | the Dirigent starts the executor that the catalog names for stage and role; the tier also depends on size and risk of the package |
| Gates | an instruction in the blueprint | program code: without a passed intake check, a green check command and the acceptance, nothing moves on |
| Write rights | hooks in Claude Code | in addition a check of the diff, valid for every executor |
| Cost | not recorded | budget per run, cost per step in the journal |
| Approvals | the skill asks | the Dirigent halts and waits for your decision |

The most important principle: the AI reads and writes, the code computes and checks. Applied here, the models work in the phases, and a program without a language model decides what happens next.

## Target picture

The core knows only five terms: flow, package, executor, gate and evidence. Everything specific to a field lives in interchangeable playbooks.

```mermaid
flowchart TB
  subgraph E["Inputs"]
    E1["Command line, first"]
    E2["Schedule, read-only runs only"]
    E3["Chat, later"]
  end
  subgraph K["Core, without a language model"]
    K1["Flow machine"]
    K2["Team distribution"]
    K3["Gates: evidence and diff check"]
    K4["Budget"]
    K5["Journal"]
    K6["Preflight check"]
  end
  subgraph X["Extension points"]
    X1["Playbooks: phases, gates, roles"]
    X2["Catalog: tiers and capabilities"]
    X3["Executor contract with contract tests"]
  end
  subgraph A["Agent programs, of equal rank"]
    A1["Claude Code"]
    A2["Codex"]
    A3["OpenCode"]
  end
  subgraph W["Further executors"]
    W1["Model via API, read-only"]
    W2["Tool: image, sound, 3D"]
    W3["Script: check command"]
    W4["Human: approval"]
    W5["Mock for tests"]
  end
  P["Project store: results, state, journal, evidence"]
  E --> K --> X
  X --> A --> P
  X --> W --> P
```

**What “general” means.**

- The core knows nothing about any field. It decides which package is next, whether the evidence is there and whether the budget suffices. For that it needs no language model.
- A playbook describes one kind of work: phases, gates, required evidence and roles as data. The first two playbooks are software development and game development from the plugin. Further ones (research with a report, document review, recurring reports) need no new code.
- An executor is anything that fulfills the contract: assignment in, result with evidence out.

**Independent of Claude Code.** No executor is preferred. It follows:

| Earlier draft | Now |
| --- | --- |
| The Dirigent starts Claude Code with the plugin, the team runs there as subagents | The Dirigent distributes itself: one call per role, each writes its note file, a lead call brings them together |
| Write rights through hooks, diff check as an addition | A working folder of its own and the diff check are the protection and apply the same to every executor |
| The plugin's team skills steer the phase | The phase is data in the playbook |

One limit remains: a pure model via API cannot change files and cannot start tests. Implementer and test author therefore always need an agent program with tools, just not necessarily Claude Code. The Dirigent does not build a tool loop of its own. For reading roles a model via API is enough if the Dirigent provides the files.

Three measures secure the independence:

- **The mock as the first executor.** The tests of the core run with a fake executor, without any agent program installed.
- **Contract tests for every executor.** Every real executor must pass the same tests.
- **Two real executors from the start.** Stage 2 only counts as passed when the same acceptance runs through two different programs.

**Contract of the executors.** Every executor gets the same and delivers the same, whether Claude Code, another program or you:

|  | Content |
| --- | --- |
| Input | assignment file, working folder, allowed write area, tier from the catalog, budget |
| Output | result as JSON (status, path of the notes, cost), plus the diff in the working folder |
| Check by the Dirigent | diff within the write area, the project's check command green, required files present |
| On error | at most three attempts, then a replacement from the catalog or a hold |

**Flow as data.** The phases, their inputs, outputs and gates are in a file, not in the code. The basis is the two workflows that the plugin already keeps as a table. A new workflow is then a new entry. How a playbook is built is described in the section “Structure of a playbook”.

**State in the repository.** Per project one file `docs/flow/state.json` (which phase is closed, with which commit and which result) and a running journal `docs/flow/journal.jsonl` (every step with executor, model, duration, cost, result). Both are versioned and thus also the evidence of the procedure. The state file also names the version of the playbook the project runs with. A newer playbook is not silently slipped under a running project but offered as a migration that can be checked.

What is taken over from existing repositories is listed in [`../third-party.md`](../third-party.md).

## States, evidence and findings

These three rules apply to every playbook. They come mostly from scrum-skill and ponytail (see [`../third-party.md`](../third-party.md)).

**Five states of a package.** The flow machine knows no single “done” but five states that are reached one after the other:

| State | means | who sets it |
| --- | --- | --- |
| `integrated` | merged into the package's branch | Dirigent |
| `done` | evidence gate green: criteria evidenced, check command green, diff within the write area | Dirigent |
| `accepted` | acceptance passed and confirmed by you | you |
| `shipped` | runs where it is used | you |
| `published` | accessible to third parties | you |

What is not `done` at the end of a run goes back into the backlog without partial credit. On closing, the Dirigent freezes the snapshot in the journal; later reports compute with this snapshot and not with a number changed afterwards.

**Evidence applies to one snapshot.** Every piece of evidence in the journal names the commit, the command and the environment it applies to. If a file changes afterwards, the evidence for this file expires, and the evidence gate requires it anew. For tools and executors the journal distinguishes four states: `selected` (in the plan), `available` (preflight check passed), `loaded` (started or connected), `executed` (the result is there as a file). Only `executed` counts as evidence. This is the technical answer to the failure pattern “invented actions”.

**Findings are data.** Every reviewing role delivers findings in a fixed format that the Dirigent can analyze without a model:

| Field | Content |
| --- | --- |
| Id | role abbreviation and number |
| Kind | `error`, `risk`, `load`, `test_missing`, `rule`, `lean` |
| Severity | `critical`, `important`, `cosmetic`; plus whether it blocks the package |
| Case | the input or situation that leads to the wrong result |
| Location | file and line, commit |
| Proposal | what to change and what happens if it stays |
| Status | `open`, `fixed`, `rejected` |

A finding without a concrete case is not accepted as a finding by the Dirigent but kept as an open question. The kind `lean` reports code that is not needed: what can be deleted, something already present that was not used, a new dependency for a few lines, an abstraction with a single implementation, files in the diff that do not belong to the package. For this, reviewing roles get not only the diff but also the callers of the changed functions and the tests.

## Structure of a playbook

A playbook is a folder with data. The core reads it without understanding its content.

| Part | Content |
| --- | --- |
| Flow | phases and stages with kind (automatic, accompanied, you), order and ways back |
| Roles | role text per role, write right, required capabilities |
| Working method | extra rules given to a role, independent of the executor |
| Gates | one file per gate (see below) |
| Strictness | what `light`, `standard` and `full` mean in this playbook |
| Building blocks | question lists and templates, for example genre building blocks in the game playbook |
| Checks | per stage a description of what must happen and what must not |
| Version | number of the playbook, stands in the state file of every project |

**Gates as files.** Every gate is a file of its own with fixed fields. The pattern comes from Claude-Code-Game-Studios, there for decisions of the lead roles.

| Field | Content |
| --- | --- |
| Trigger | after which stage the gate stands |
| Kind | `code` (the Dirigent checks without a model) or `verdict` (a role judges) |
| Provided | which files and information the check gets |
| Check | for `code` the conditions, for `verdict` the check question word for word |
| Verdicts | the allowed results, for example `passed`, `gaps`, `failed` |
| Way back | where each verdict leads |

Gates of the kind `code` are for example the intake gate, the evidence gate and the diff check. Gates of the kind `verdict` are review and acceptance. A verdict outside the allowed list counts as a failed call for the Dirigent, not as agreement.

**Working method.** The field attaches rules to a role that have nothing to do with the executor. For the implementer this is the ladder from ponytail: Does it need to exist? Does it already exist in the project? Can the standard library or the platform do it? An already installed dependency? Does it work in one understandable line? Only then the minimum. Plus the list of what is never cut (input validation, error handling against data loss, security, accessibility), and the duty to report what was left out and shortcuts. Because the rules are text in the playbook, they apply the same to every agent program.

**Strictness.** One switch in the project sets three things together; a single phase can differ.

| `strictness` | Roles per stage | Cross-check | Documents |
| --- | --- | --- | --- |
| `light` | at most two specialist roles and the reality checker | only critical findings | brief |
| `standard` | two to three specialist roles and the reality checker | critical and important findings | normal |
| `full` | all roles of the stage | every finding | detailed |

Gates of the kind `code` apply unchanged at every strictness. `light` saves calls and text, not evidence. The command `dirigent plan` shows the effective strictness and the cost before anything starts. The default is `light`; it is raised when findings only show up late.

**Checks of the playbook.** Every stage has a description in two lists: what must happen, what must not happen. The tests of the core play every stage through against the mock and check the order, the gates and the ways back. Whether a real executor follows the role text only a trial run shows; its result is kept with date, executor and model next to the playbook.

## Overall flow from the idea to the pilot

The Dirigent leads the whole flow from the idea on. Every stage has one of three kinds:

| Kind | Who works | Examples |
| --- | --- | --- |
| Automatic | the executor alone, the Dirigent checks | research, tests, implementation, review, acceptance |
| Accompanied | you in a conversation with an agent; the Dirigent prepares and checks the result | exploration, concept, game design |
| You | only you | approvals, merge, pilot, decision on improvements |

```mermaid
flowchart TB
  I["Idea as a short text"] --> ER
  subgraph ER["Exploration"]
    ER1["Research, roles in parallel (automatic)"] --> ER2["Conversation on open questions (accompanied)"] --> ER3["Approval (you)"]
  end
  subgraph KO["Concept"]
    KO1["Draft with a critique round (automatic)"] --> KO2["Conversation on decisions (accompanied)"] --> KO3["Set release target and scope (you)"]
  end
  subgraph BA["Backlog"]
    BA1["Packages with criteria, size and risk (automatic)"] --> BA2["Intake gate, without a model"] --> BA3["Order by value (you)"]
  end
  subgraph PL["Package run"]
    PL1["Tests and implementation (automatic)"] --> PL2["Review and acceptance (automatic)"] --> PL3["Merge (you)"]
  end
  subgraph PI["Pilot"]
    PI1["Build a version (automatic)"] --> PI2["Real use (you)"] --> PI3["Findings with an F id (accompanied)"]
  end
  subgraph RE["Retrospective"]
    RE1["Check old improvements (automatic)"] --> RE2["At most three new ones (accompanied)"] --> RE3["Adopt into the playbook (you)"]
  end
  ER --> KO --> BA --> PL --> PI --> RE
  PL -. "criterion wrong or unclear" .-> BA
  PI -. "finding refutes an assumption" .-> KO
  PI -. "finding becomes a new package" .-> BA
  RE -. "changed playbook" .-> BA
```

In exploration and concept the same three steps apply: roles do the groundwork automatically, you clarify in a conversation, a gate without a model checks the result (required files present, statements with a source `Q-`, assumptions marked as `A-`, open questions answered), plus your approval. For the conversation the Dirigent opens an agent program of your choice in the project, with assignment and notes already loaded.

**Scope as a baseline.** With your approval at the end of concept and backlog, the Dirigent records the scope of the release in the journal: number and ids of the packages. Every later addition, split or removal is an entry of its own with date and reason. The daily report puts baseline and current state side by side. This makes it visible when a release grows; that is the main risk (section “Risks”).

**Release target.** Together with the scope, your approval records a target for the release, in one or two sentences: what is different for users afterwards. Every package states whether it serves the target. When pulling, packages for the target go first. A package that does not serve it only goes into the release with your decision and is then recorded in the journal as a change of scope. Pilot and retrospective record whether the target was reached: reached, partly or not. This is the counterpart of the sprint goal in Scrum.

**Retrospective.** After the pilot, or after a fixed number of packages, a stage of its own follows. First every open improvement from the last round gets a result from the journal: effective, not effective, not checked. Then at most three new ones are added, each with an observable feature such as “at most one round of rework per package”. What you adopt changes the playbook itself (a rule, a gate, a role) and gets a new version. Refuted assumptions go back into the concept.

**Prototype before the design (game playbook, optional).** If everything depends on whether the core loop is fun, a stage comes before the design that builds the smallest playable version from a one-page description. Its result states `built`, `missing` or `broken` per point and stays in the state “not yet played by any human” until you have played it.

## Path of a package

Every stage is a call of its own with a write right of its own.

1. **Tests first.** The test author writes the tests from the acceptance criteria. It may only change test files.
2. **Implementation.** The implementer builds until the tests are green. It may not change the tests. It gets the working method “as little new code as possible” and reports what it reused, what it left out and its shortcuts.
3. **Evidence gate.** The Dirigent runs the check command itself and checks the diff and the required files. Pure code without a model. If the package passes, it is `done`.
4. **Review.** The reviewing roles read in parallel and independently: the diff and the code it touches. Each writes findings in the fixed format, including the kind `lean`.
5. **Acceptance.** The reality checker checks last against the acceptance criteria, never on the same model as the implementer.
6. **You.** You confirm the acceptance (`accepted`) and decide on the merge.

```mermaid
flowchart TB
  T["1 Write tests (test author)"] --> U["2 Implement (implementer)"]
  U --> B{"3 Evidence gate"}
  B -- "green" --> R{"4 Review"}
  B -- "red: error output as the assignment" --> N["Rework, at most three rounds, the third one tier higher"]
  R -- "no blocking finding" --> AB{"5 Acceptance"}
  R -- "blocking finding: only the list of findings" --> N
  AB -- "accepted" --> M["6 Merge (you)"]
  AB -- "not accepted: reasoning per criterion" --> N
  N --> U
  N -- "after three rounds" --> H["Hold: you decide"]
  AB -- "criterion wrong or unclear" --> BL["Back into the backlog"]
```

Findings are data with a status (open, fixed, rejected), not prose.

| Trigger | Back to | What is checked then |
| --- | --- | --- |
| Evidence gate red | implementer, with the error output as the assignment | the evidence gate again |
| Blocking finding in the review | implementer, only with the list of findings | the whole evidence gate, the review only for the findings concerned |
| Not accepted | implementer, with the reasoning per criterion | everything from the evidence gate on |
| Criterion wrong or unclear | the backlog phase, not the implementer | the package starts anew |

- **At most three rounds, the third one tier higher.** Rounds are counted per identical failed check; a different approach does not reset the count. After the second unsuccessful round the third automatically runs one tier higher (see “Choice of the tier”). If it fails too, the Dirigent halts and you decide: shorten the scope, change a criterion or take another executor.
- **Non-blocking findings move into the backlog** and become packages of their own. The same applies to shortcuts reported by the implementer.
- **Evidence expires with the code.** After every rework only evidence for the new commit applies; that is why the check starts again at the evidence gate.
- **Every round is in the journal.** The rework rate appears in the daily report.
- **Who decides “blocking”:** the reviewing role proposes the severity together with whether it blocks; the strictness decides which findings count. You can overrule it at the hold.

## Switches, lessons and knowledge

A playbook defines which stages and roles exist; the project defines which of them run.
Stages are switched off with `"phases": {"<stage>": false}`, roles with `"roles": {"<role>": false}`,
optional roles such as `accessibility`, `privacy` and `interfaces` are switched on with `true`. Required remain
the gates, the acceptance, the implementation and your holds; the code refuses a project file that tries to
switch them off (DI-49). `dirigent options` shows the state.

What a project has learned is in `docs/flow/lessons.jsonl` (format in [`../formats.md`](../formats.md)).
The retrospective writes its improvements there, repeated findings with missing context become
proposals, and only your confirmation makes a lesson effective. Before every assignment the code chooses up to three
matching lessons and puts them into the frame as data (DI-50, DI-51). If you have knowledge across project boundaries,
such as a graph of your own over several repositories, connect it through `"knowledge": {"command": [...]}`; without the
entry nothing happens (DI-52).

## Place of work and tools

Programming happens in the project repository, but never on the main branch. For every package the Dirigent creates a working folder of its own (Git worktree) on a branch of its own and starts the implementer there. The place is the machine the Dirigent runs on; packages with local tools need your PC.

```mermaid
flowchart TB
  D["Dirigent: creates, checks, calls"] --> AO
  subgraph AO["Working folder of the package, own branch"]
    AG["Agent program: writes code"] --> LW["Local tools: Blender, Godot"]
  end
  DU["You"] -- "approval" --> BW["Paid tool: Meshy"]
  D -- "calls" --> BW
  BW -- "stores a file" --> AO
  AO -- "pull request" --> HZ["Main branch"]
  DU -- "merge" --> HZ
```

|  | The Dirigent steers | The agent steers |
| --- | --- | --- |
| Examples | Meshy, image and sound services | Blender script, Aseprite, Godot |
| Reason | cost, keys, hold before the call | many small steps, check the result at once |
| How | a step of its own in the flow with the executor “tool” | a capability the catalog grants to the step |

Example 3D model: the agent writes the assignment for the model as a file. The Dirigent halts, names the cost and waits for your approval. Then it calls the tool and stores the result in the working folder. The agent builds the file in. This way no agent gets hold of a paid key.

## Models per stage and role

Every stage and, within a stage, every role can get a model or program of its own. Example for the project file (names are placeholders):

```json
"strictness": "light",
"phases": {
  "tests":          { "executor": "opencode", "model": "provider-a/model-x" },
  "implementation": { "executor": "codex" },
  "review":         { "executor": "model-api", "model": "provider-b/model-y",
                      "roles": { "security": { "model": "provider-c/model-z" } } },
  "acceptance":     { "executor": "claude-code", "tier": "strong", "think": true, "strictness": "full" }
}
```

- Implementer and test author need an agent program. The model behind it is free, as far as the program allows.
- Review and acceptance can run on a pure model via API. The Dirigent provides diff, criteria and test output.
- Fixed rule: the acceptance never runs on the same model as the implementation. The preflight check reports a violation before the run starts.
- Before another model goes into the catalog, it needs a comparison run on the same package.
- `strictness` applies to the whole project; a phase can differ. In the example everything runs light, only the acceptance full.

**Choice of the tier.** Before, a small change and a large refactoring in the same stage would have got the same tier. That is why the tier of a step now follows in a fixed order, without a model:

1. **Base value** from the catalog for stage and role.
2. **Size and risk** of the package from the backlog: `size` (small, medium, large) and `risk` (low, medium, high). If one of the two features for raising applies, the tier goes up by one. If both features for lowering apply, it goes down by one, but only at stages that allow it; the acceptance never goes down.
3. **Escalation** after the second unsuccessful round of the same check by one more tier.
4. **Limits** last: the highest tier is `strong`; the provider must be allowed for the project; the acceptance never runs on the model of the implementation. If raising violates a limit, the allowed value stays, and plan and report say so.

The order of the tiers is `cheap`, `standard`, `strong`. Example for the project file:

```json
"tier_choice": {
  "raise_if":  { "size": "large", "risk": "high" },
  "lower_if":  { "size": "small", "risk": "low" },
  "lower_allowed": ["tests", "review"],
  "escalation_after_rounds": 2
}
```

- `dirigent plan` shows the chosen tier per step with its reason, for example “strong: base value standard, risk high”. The journal records the same reason.
- The backlog roles propose size and risk, you confirm them when ordering by value. High risk means for example: security, money, data loss, personal data, external interfaces.
- If size or risk is missing, the base value applies. The Dirigent does not estimate afterwards.

**Distributing is not OpenClaw.** The Dirigent distributes steps to models and programs by these fixed rules. OpenClaw distributes something else, namely messages from chat channels to agents. It would at most come into question as an input, and Hermes is intended for that.

**Measuring and proposing instead of learning.** The journal records per step stage, role, tier, model, size, risk, rounds, cost and result. From this the report shows per stage, tier and size class:

- number of packages,
- rounds per package (rework rate),
- share accepted the first time,
- cost per accepted package.

From a minimum count per cell on (value in the project file; assumption so far 10) the Dirigent puts proposals for the catalog in the retrospective, with the numbers as evidence, for example: “review on small packages at `cheap` with the same rate as at `standard`, at a third of the cost.” Comparisons are only made within the same size class and the same price date; below the minimum count it says “too little data”. You decide. An adopted proposal changes the catalog as a new version. The Dirigent never switches by itself.

**Deliberately no learning routing.** A system that learns by itself which model wins at which task brings little here:

- The packages are few and very different; no reliable rule can be learned from them.
- The result is blurred: a model that happens to get easy packages looks better than it is.
- Model generations change every few months; what was learned goes stale.
- A learned choice is hard to explain and to test. That contradicts the principle that fixed code decides.
- Whoever optimizes for cost slides to cheap models, and the approval of providers per project would still have to apply firmly.

A new assessment only pays off when more than a hundred comparable packages per stage are available and the models have stayed the same for a while. The number is estimated, not evidenced.

## Input

The input has three parts:

| Part | Where | How often |
| --- | --- | --- |
| Settings: playbook, models per stage and role, check command, budget | project file in the repository | once per project |
| Assignment: the package with acceptance criteria, size, risk and relation to the release target | backlog file in the repository | per package |
| Start and approvals | command | per run |

```
dirigent status                 # all projects: next package, open holds
dirigent idea demo "…"           # creates the idea file and opens the exploration
dirigent ready demo              # preflight check for the project
dirigent plan demo P-012         # shows stages, roles, tiers with reason, models, cost; starts nothing
dirigent run demo P-012          # starts the run up to the next hold
dirigent approve demo P-012      # confirm a hold
dirigent report                 # daily report from the journal
dirigent metrics demo           # per stage, tier and size; proposals for the catalog from the minimum count on
dirigent board                  # writes the overview as one HTML file
dirigent run demo P-012 --role security=provider-b/model-y   # model of a role for one run
```

Order of the inputs: the command line first. Already in stage 2, `dirigent board` writes a single HTML file from state and journal: packages per state, open holds, findings, cost, scope against the baseline. It needs no server, can be opened in the browser and shows missing values openly as missing. The pattern comes from the dashboard of scrum-skill, without its burndown and velocity. A board with buttons for approvals only follows after that, chat last. Each of these views is only a window onto the same files; there is no second data store.

## Operating rhythm

The following points come from the keynote “When the Machine Can Think” by Jeff Sutherland (2026), slides 5 to 16. Its structure of board, operating layer, execution and interchangeable models matches the target picture above. New for us is the fixed rhythm of a run.

1. **Preflight check.** Before every run the Dirigent checks the environment: catalog resolvable, tools reachable, keys valid, check command green on the main branch. A fault goes as an obstacle onto a list in the project (`docs/flow/obstacles.md`) and the run does not start.
2. **Pull.** The Dirigent takes the topmost package that is ready to start: intake check passed, dependencies completed. Packages for the release target go first. Exactly one package runs per implementer.
3. **Work.** The executor works on the package according to its contract.
4. **Evidence gate.** A package only goes into the acceptance when the evidence is there as files: test output, paths of the results, journal. The Dirigent runs the check command itself and does not rely on the role's statement.
5. **Acceptance by a different reviewer.** As soon as a second provider is connected, the acceptance never runs on the same model as the implementation.
6. **Daily report.** At the end the Dirigent creates a short report from the journal: what reached which state, what was rejected and reworked, what it cost, how the scope stands against the baseline and which tiers were chosen for which reason. The code fills in the numbers, not a model.
7. **Retrospective.** After the pilot or after a fixed number of packages: record whether the release target was reached, check old improvements, set at most three new ones, put proposals for the catalog from the metrics, change the playbook.

**Checklist for the acceptance.** The keynote names six typical failure patterns of agents. Each one becomes a check:

| Failure pattern | Check |
| --- | --- |
| Self-confirmation | The Dirigent runs the tests itself |
| Mutual rubber-stamping | Reviewers see the verdict of the others only after their own |
| Parallel infrastructure | The implementer's working method asks first whether it already exists in the project; the guardrails reviewer reports a second way as a finding of the kind `lean` |
| Overloaded commits | A commit only touches files of the package; unrelated files are a finding of the kind `lean` |
| Watered-down language | The report says “not tested” literally |
| Invented actions | Claimed commands are matched against the journal; only the state `executed` counts as evidence |

**Placement in the stages.** Preflight check and daily report belong to stage 2. Evidence gate, one package per implementer and the checklist belong to stage 3. The rule that the acceptance never runs on the model of the implementation applies from stage 2 on, as soon as two executors are connected. The check of the commits would also fit as a hook in the plugin; that is not built yet.

**Deliberately not adopted.** Daily automatic updates of all programs: versions are pinned and updated deliberately. Leaderboard and story points: they measure speed, not value. The keynote's numbers on speed and cost are not evidenced on the slides and do not go into the planning.

## Scrum values and events

Scrum names five values: commitment, focus, openness, respect and courage. They are meant for people. With agents they can only be implemented as rules that the code enforces or a gate checks. With you they come into play at the holds. Rules marked “new” are added with this version.

| Value | Rule in the Dirigent |
| --- | --- |
| Commitment | release target (new) and scope as a baseline with your approval; criteria and tests before the implementation; the five states as a shared definition of “done” |
| Focus | one package per implementer; packages for the release target first (new); a scope you can accept within a week; working method “does it need to exist?” |
| Openness | evidence per snapshot; “not checked” literally; journal and board; scope against the baseline; the reason of every tier choice (new) |
| Respect | roles stay within their write area; reviewers see foreign verdicts only after their own; your decisions apply until you take them back, and a role that thinks a decision is wrong writes a finding or an open question instead of changing it itself (new) |
| Courage | the acceptance starts with the verdict “not accepted” and only changes it with evidence (new); exploration and concept offer “stop” and “change of course” as valid results; halt after three rounds instead of endless rework; reworks are in the daily report |

The three pillars of Scrum are covered: **transparency** through journal, board and evidence, **inspection** through gates, review, acceptance and pilot, **adaptation** through the ways back, the retrospective and the proposals for the catalog.

The events of Scrum have these counterparts:

| Scrum | In the Dirigent |
| --- | --- |
| Product goal | target from the approved concept |
| Sprint | release with the scope you can accept within a week; a fixed length is not prescribed |
| Sprint goal | release target |
| Sprint planning | backlog phase with size, risk and order by value |
| Daily scrum | daily report from the journal, no meeting |
| Sprint review | acceptance per package, pilot per release |
| Sprint retrospective | retrospective |
| Definition of done | the states `done` and `accepted` with their evidence |

**Deliberately not adopted:** story points, velocity and burndown, because they measure speed and not value; a fixed sprint length; product owner and scrum master as roles of agents. You are the product owner. The Dirigent takes over the framing tasks of a scrum master only as rules, without a judgment of its own.

## Security and cost

A program that starts agents without you watching needs harder limits than a session you accompany. Four rules apply to every executor.

- **A working folder of its own.** Every writing step runs in a Git worktree of its own on a branch of its own. The main branch is never changed directly.
- **Diff check before taking over.** The Dirigent compares the diff with the write area of the step and the locked paths from `.claude/workflow.json`. A violation discards the whole step. This replaces the hooks for programs that know none, and complements them with Claude Code.
- **No push to the main branch, no merge, no release.** The Dirigent at most pushes the package's branch and opens a pull request. You decide on the merge.
- **Holds.** Before every paid tool, before every phase with an external effect and after three unsuccessful attempts, the Dirigent halts and names what needs to be decided.

**Cost.** Every run gets a budget. Claude Code reports the cost per call in its JSON output; the Dirigent sums it up in the journal and aborts when the budget is reached. A full team with seven roles still costs about seven times a single session, only now you see it before and after.

**Credentials.** Keys are only in environment variables of the machine, never in the repository, the catalog or the journal. Every executor only gets the variables its catalog entry names.

**Isolation.** A worktree only separates files. Unattended runs therefore run executor and check command in a container that only sees the worktree. Keys only go in by name. The envelope must set this; a run without a container needs a reason (DI-37, `docs/usage.md`).

**Security review in two places.** For the Dirigent itself there is a review after Cloudflare's security-audit skill in the guided mode (`docs/security/`). For the projects it works on, the security reviewer of the review stage takes over with its checklist by attack classes (`roles/security/attack_classes.md`). A skill of its own is not needed for this.

**Unattended runs.** Only runs approved by an envelope start without you; they run isolated and stop at the same holds. Everything that has an effect outside (merge, release) stays with you.

**Private repositories.** For projects with confidential code, code only goes to providers you have allowed for it (`"private": true` in the project file). For this the catalog has a field per entry that says which projects may use it.

## Risks, assumptions and open questions

The biggest risk: building is cheap, so the scope grows. A Dirigent makes building even cheaper. That is why the pilot and the acceptance by you remain fixed holds that it cannot skip.

| Risk | Countermeasure |
| --- | --- |
| The Dirigent automates a flow that is not yet proven | stage 1 first; stage 2 read-only |
| Phases with a conversation (exploration, concept, design) cannot run without you | they stay interactive; the Dirigent only checks their result and moves on |
| Yet another program that has to be maintained | keep it small: no tool of its own for files or commands, only calls of existing programs |
| Foreign models deliver worse role work | a comparison run against Claude per executor before it goes into the catalog |
| Cost runs up unnoticed | budget per run, abort when reached, cost in the journal |
| The strictness becomes an excuse to save checks | gates of the kind `code` apply at every strictness; `light` only saves roles and text |
| The implementer's ladder cuts what is needed | a fixed list of what is never cut; tests come from the test author and not from the implementer |
| Size and risk are misjudged | the escalation after the second failure catches judgments that are too low; the metrics show whether the classification holds |
| Proposals for the catalog rest on too few or unequal packages | minimum count per cell, comparison only in the same size class and the same price date, you decide |
| State file and reality drift apart | the state is derived from the files in the repository and only added to, not freely maintained |

**Assumptions that stage 2 has to check first**

- A-01: At least two agent programs fulfill the executor contract in a call without a user interface (assignment as text, work in the working folder, result parseable). For Claude Code this is shown by real runs (see the README); Codex and OpenCode are only checked against reproductions of their output.
- A-02: Every executor reports its cost or its usage so that the Dirigent can sum it up.
- A-03: The whole thing runs on Windows, including worktrees and program lookup.
- A-04: The role texts deliver usable results on other models too. So far they are only meant for Claude models, and there they have only run in a few trial runs.

**Defaults**

They apply until real runs show something else, and can be changed per project.

- Place: the machine the Dirigent runs on. A server is not intended.
- Providers: each catalog entry states which projects may use it and whether it may see private repositories.
- Executors: Claude Code is the default. Codex and OpenCode are connected, but only checked against reproductions.
- Budget per run: 10 USD, unless something else is given when registering.
- Project file: `.claude/workflow.json`, the same file that a Claude Code plugin with the same formats reads ([`../formats.md`](../formats.md)). The Dirigent's own values are in the section `"dirigent"`; `dirigent.json` is only read when the file is missing.
- Blocking finding: the reviewing role proposes the classification, the strictness decides which findings count, you can overrule.
- Retrospective without a pilot: after 5 packages (`retro_after_packages`).
- Strictness: `light`; projects with sensitive data enter `"strictness": "standard"`.
- Size and risk: the backlog roles propose, you confirm when ordering by value.
- Threshold for proposals for the catalog: 10 packages per stage, tier and size (`metrics_minimum_count`).
- Lowering the tier: only for tests and review (`lower_allowed`), never for the implementation of large packages and never for the acceptance.
