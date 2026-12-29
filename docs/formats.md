# Formats

The Dirigent reads and writes a few files in a fixed format. This page describes them
completely, so that other tools (for example a Claude Code plugin that maps the same
flows into one session) can read and write them without knowing the Dirigent. If a format
changes so that old readers no longer understand it, its version number goes up and the
entry in `CHANGELOG.md` names it.

| File | Version | Who writes |
| --- | --- | --- |
| `.claude/workflow.json` | 1 | human (`dirigent init` creates it) |
| `docs/backlog.csv` | 1 | human or a planning tool |
| `docs/flow/lessons.jsonl` | 1 (field `format`) | Dirigent and human through `dirigent lesson` |
| `docs/handoff/*.md` and `CURRENT.md` | 1 | Dirigent after every package run |
| Knowledge graph (`dirigent knowledge --format json`) | 1 (field `format`) | Dirigent, output only |
| `docs/flow/journal.jsonl` | internal | only the Dirigent; other tools read at most |

Before version 1.0 the keys, values and paths had German names (`pruefbefehl`, `docs/ablauf/`,
`docs/uebergabe/` …). The Dirigent still reads them: old keys and values are translated
when read, and old folders are moved once to the new names (see [`CHANGELOG.md`](../CHANGELOG.md)).

## Project file `.claude/workflow.json` (version 1)

A JSON object. Keys on the top level apply to all tools that read the file.
The section `"dirigent"` holds values only for the Dirigent and takes precedence over the
general ones. Keys that start with `_` are notes and are skipped.
If the file is missing, the Dirigent reads `dirigent.json` in the root folder with the same
keys. For the check command and the gates it is always read from the main branch.

### General keys

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `name` | text | folder name | name of the project |
| `check_command` | list of texts | required | command without a shell, as in CI; the evidence gate runs it |
| `playbook` | text | `software` | `software`, `game`, `documentation`, `business_idea` or a folder of your own |
| `main_branch` | text | `main` | branch the working folders branch off from |
| `backlog` | path | `docs/backlog.csv` | backlog, CSV with semicolons or a JSON list |
| `notes_dir` | path | `docs` | folder for handoffs |
| `phases` | object | `{}` | per stage `false` (off), a catalog entry (model) or an object with `strictness`; other values (such as lists of a plugin) are skipped |
| `locked_paths` | list | `[]` | path patterns no executor may change |

### Section `"dirigent"`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `catalog` | path | bundled catalog | tiers and models |
| `strictness` | text | `light` | `light`, `standard` or `full`; per stage under `phases.<stage>.strictness` |
| `private` | yes/no | `false` | only catalog entries with `private_allowed` |
| `timeout_seconds` | number | 3600 | time limit per step |
| `roles` | object | `{}` | per role `true` (switch an optional role on) or `false` (switch off) |
| `capabilities` | object | `{}` | `{"net": false}` takes the web tools away from roles |
| `lessons` | object | `{"count": 3}` | number of confirmed lessons per assignment; `"valid_days"` (default 180) sets the expiry date; `"off": true` switches off; `"graph": false` chooses only by keywords |
| `knowledge` | object | `{}` | `command` (list), `chars` (default 4000), `timeout_seconds` (default 30) |
| `handoff` | object | `{"off": false}` | handoff after every package run; `"format": "de"` writes German labels |
| `traceability` | object | `{"required": false}` | every criterion needs a test that names the package ID and the criterion |
| `pull_request` | object | `{"open": true}` | pull request after the acceptance |
| `guard` | object | `{"mode": "signal"}` | guard over every step: `signal`, `block` or `off` (unattended at least `signal`) |
| `tier_choice` | object | `{}` | for example `escalation_after_rounds` |
| `parallel` | number | 3 | at most this many roles of a stage at the same time |
| `issues` | object | – | GitHub issues as packages (DI-72): `repo` (otherwise `mirror.repo`), `label` (default `dirigent`) |
| `mirror` | object | – | GitHub project: `owner`, `number`, `repo`, `read_back`, `approvers`, `reasons`, `foreign_account` |
| `notification` | object | – | ntfy or a webhook; `"off": true` |
| `schedule` | object | – | nightly runs; `"off": true` |
| `retro_after_packages` | number | 5 | retro after this many accepted packages |
| `metrics_minimum_count` | number | 10 | minimum number of runs before metrics are rated |
| `loop_brake_factor` | number | 5 | halt when a stage costs this much more than usual |
| `loop_guard` | object | `{"count": 3}` | halt when the same command fails this often with the same error; `"off": true` switches it off |
| `secrets_exceptions` | list | `[]` | path patterns the secret search skips |
| `red_before_green` | yes/no | `true` | new tests must be red without the implementation (evidence gate) |
| `variants` | object | – | best-of-N (DI-76): `count` (2 to 5), `from_risk` (default `high`), `stage` (default `implementation`) |
| `redirect` | yes/no | `true` | if all entries of a tier fail technically, redirect once to a higher tier |
| `limits` | object | `{}` | `tokens_per_run`, `tokens_per_package`: halt as soon as the reported tokens reach them |
| `measure_command` | list of texts | – | measurement for packages on the track `performance`; the last number of the output counts |
| `measurement` | object | `{"runs": 5}` | `runs` per state, `direction` `smaller` (default) or `larger` |
| `extra_checks` | list | `[]` | further commands as evidence in the evidence gate: per entry `name`, `command` (list), `blocked` (default `false`), `timeout_seconds` |

Example:

```json
{
  "name": "demo",
  "check_command": "npm test && npm run lint",
  "phases": {"research": false},
  "dirigent": {
    "check_command": ["npm", "run", "verify"],
    "roles": {"accessibility": true, "quality": false},
    "capabilities": {"net": true},
    "lessons": {"count": 3},
    "traceability": {"required": true}
  }
}
```

Required are gates, the acceptance, human holds and stages that send work back for
rework. Switching them off is an error, not a silent omission.

## Backlog `docs/backlog.csv` (version 1)

CSV with semicolons and a header row, UTF-8. The order of the rows is the order
by value. Instead of CSV a JSON list with the same keys works.

| Column | Required | Content |
| --- | --- | --- |
| `id` | yes | id, for example `P-001` |
| `story` | yes | what the package should achieve (also `title`) |
| `acceptance_criteria` | yes | separated by `;` or a line break; become K1 to Kn (also `criteria`) |
| `size` | no | `small`, `medium`, `large` |
| `risk` | no | `low`, `medium`, `high` |
| `target` | no | `yes` if the package belongs to the release target |
| `depends` | no | IDs, separated by commas |
| `status` | no | `open` (default); `completed`, `done`, `accepted`, `dropped`, `discarded` count as finished |
| `epic`, `release` | no | free text for grouping |
| `slices` | no | partial steps, separated by commas |
| `planning` | no | planning level `P0` to `P4`, default `P1` |
| `area` | no | path patterns in which the package may work (for waves) |
| `track` | no | `refactor` (behavior stays, characterization tests) or `performance` (measurement before and after) |

Further columns are kept and skipped. The intake gate of the playbook sets minimum
requirements for the criteria, for the playbook `software` for example an error case.

## Lessons `docs/flow/lessons.jsonl` (format 1)

One JSON line per change, append only. For an ID the last line applies; fields
it does not name stay from earlier lines.

| Field | Content |
| --- | --- |
| `format` | `1` |
| `id` | `L-01` (lesson) or `V-01` (improvement from the retro) |
| `kind` | `lesson` or `improvement` |
| `date` | time of the line, ISO 8601 |
| `occasion` | what happened |
| `applies` | what applies from now on |
| `evidence` | reference to a finding, commit or metric |
| `keywords` | list of lowercase words for the selection |
| `status` | `proposal`, `open`, `confirmed`, `effective`, `not_effective`, `discarded` |
| `source` | `retro`, `finding`, `catch_up`, `human` |
| `detect` | optional, list of `path:PATTERN` or `word:TEXT`: the lesson applies when one of them hits the package; then the keywords do not count |
| `expires` | optional, last day `YYYY-MM-DD` in assignments; missing in older entries, which do not expire |
| `place` | only for proposals from context findings: the file where they occurred |

Only entries with `confirmed` or `effective` that have not expired go into an assignment: first those whose `detect` hits, then by the
overlap of the keywords with the package, on a tie the newer one.

```json
{"applies": "Always store date values with a time zone", "date": "2026-12-01T22:14:03+00:00", "evidence": "finding R-03", "format": 1, "id": "L-01", "keywords": ["date", "timezone", "export"], "kind": "lesson", "occasion": "Time zone was missing in the export", "source": "human", "status": "confirmed"}
```

## Knowledge graph (format 1)

The graph is not stored but built on every call from the journal, the state and
`lessons.jsonl`: it is a view, not a source. A journal with a broken
hash chain gives no graph but an error. `dirigent knowledge <project> --format json`:

```json
{"format": 1,
 "nodes": [{"id": "lesson:L-01", "kind": "lesson", "name": "L-01", "status": "confirmed", "applies": "…"},
           {"id": "file:src/calculator.py", "kind": "file", "name": "src/calculator.py"}],
 "edges": [{"from": "lesson:L-01", "kind": "concerns", "to": "file:src/calculator.py"}]}
```

| Node kind | Key |
| --- | --- |
| `package` | package ID |
| `file` | path in the repository |
| `finding` | `<package>/<id>` |
| `lesson` | `L-xx` or `V-xx` |
| `word` | keyword |

| Edge | from → to | arises from |
| --- | --- | --- |
| `changes` | package → file | a step with a commit that changed the file |
| `found_in` | finding → package | finding in the state |
| `concerns` | finding → file, lesson → file | location of the finding, field `place` of the lesson or its finding |
| `arose_from` | lesson → finding | `evidence` of the lesson names package and id, for example `P-001 Q-1` |
| `used_in` | lesson → package | event `lessons_chosen` in the journal |
| `keyword` | lesson → word, package → word | keywords of the lesson and of the package |

## Handoff `docs/handoff/` (version 1)

After every package run a file `<YYYY-MM-DD>-dirigent-<package>.md` and the pointer
`CURRENT.md`, which points to the newest one. The folder lies under `notes_dir`.
Structure:

```markdown
# Handoff 2026-12-02 – Dirigent, package P-001

- Snapshot: `<commit, 12 characters>` on `<branch>`
- Phase: <stage> (Dirigent, playbook <name>)
- Working directory: clean
- Check command: `<command>` → green | red | not run
- State: <state>

## Changed
- `<path>`

## Evidence
- <kind> for `<commit>` → <result>, <file or reason>

## Decisions
- <reason>: <decision>, made by a human

## Closing
- <package>: <closing word> – <one line>

## Open
- blocked: <text>, needs: <what>
- finding <id>: <case>, owner: next run

## Next step

<one sentence>
```

The closing word is one of five: `Done`, `Partly done`, `Not done`,
`Already done`, `Duplicate`. A run up to a hold is `Partly done`.
Readers should find sections by their headings and skip unknown sections.

With `"handoff": {"format": "de"}` (or when `<notes_dir>/uebergabe/` already exists) the
Dirigent writes the same format with German labels to `<notes_dir>/uebergabe/` and the pointer
`AKTUELL.md`, as the German session plugin reads it: `# Übergabe`, `- Stand:`,
`- Arbeitsverzeichnis: sauber`, `- Prüfbefehl:`, `- Zustand:`, `## Geändert`, `## Belege`,
`## Entscheidungen`, `## Abschluss`, `## Offen`, `## Nächster Schritt`, and the closing words
`Erledigt`, `Teilweise erledigt`, `Nicht erledigt`.

## Role texts from a plugin

A role in the playbook (`package.json`) can carry `"source": "<path>"`, a path in
a plugin checkout. The source file has header lines between `---`, among them
`source: <origin>` (or the older `quelle:`), then a frame of its own, a separator `---` and the
original text with `##` sections. `dirigent roles-import` takes from it only the
sections on identity, mission and critical rules and writes
`roles/<role>/perspective.md` with the header line

```
<!-- generated by dirigent roles-import: source=<path> sha256=<hash of the source file> -->
```
