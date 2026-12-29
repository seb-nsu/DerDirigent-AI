# Notes on ideas taken over

The Dirigent takes over ideas from the following projects. No source code was
copied. Role texts are rewritten; the only exception are the perspectives
from agency-agents (below), which ship with licence and attribution.
The notes are also in the head of the respective modules.

## Claude Workflow Plugin

- Source: https://github.com/seb-nsu/Claude-Workflow-Plugin
- Licence: MIT, by the same author as the Dirigent
- Ideas taken over: formats of the project file and the handoff (`docs/formats.md`), tracks
  refactor and performance (`dirigent/tracks.py`), second review by another model family,
  extra checks as evidence (`dirigent/gates.py`), the choice of optional specialist roles. The
  perspectives of these roles come via the plugin from agency-agents (below).

## openrig

- Source: https://github.com/mvschwarz/openrig
- Licence: Apache License 2.0
- Ideas taken over: parking at usage limits instead of failing
  (`dirigent/usage_limit.py`), notification and growing reminders
  (`dirigent/notification.py`), redacting credentials
  (`dirigent/redact.py`), strict checking of playbooks
  (`dirigent/playbook.py`), cause and deviation in findings, honest
  partial result, planning control, acceptance via the user path, counter-check with
  seeded errors (`tests/test_counter_check.py`), waves with separate areas
  (`dirigent/wave.py`).

## superpowers

- Source: https://github.com/obra/superpowers, state `522986dabe61efd8bee711a6ffe30df679cf6195`
- Licence: MIT, Copyright (c) 2025 Jesse Vincent
- Ideas taken over, text and code rewritten:
  - review focus in the plan: the five cases no task tests, each with a test
    (`dirigent/plan.py`, from `skills/writing-plans/SKILL.md`)
  - every task names what it gets and delivers (same source)
  - check that every place names the same version (`tools/version_check.py`, from
    `scripts/bump-version.sh --check`); the comparison with the last release is our addition

## TokenEconomizer

- Source: https://github.com/microsoft/TokenEconomizer, state `7cdeb264383e9600445b1d86a6d5a4304a540ead`
- Licence: MIT, Copyright (c) 2026 Microsoft
- Idea taken over: recognize a loop by the repeated failure from the output of the agent program
  (`dirigent/loopguard.py`, from `tokeneconomizer/loopguard`). The code is our own; the rule is a fixed count
  without a judging model.

## founder-skill

- Source: https://github.com/Jakeschincariol/founder-skill
- Licence: MIT

```
MIT License

Copyright (c) 2026 Jake Schincariol

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

- Ideas taken over: the playbook `business_idea` (review round from several
  viewpoints, panel, numbers, real test), the swarm stage with counting by
  the code (`dirigent/swarm.py`), the verdict of the numbers (`dirigent/playbooks/business_idea/tools/business.py`),
  the verdict “incomplete”.

## security-audit-skill (Cloudflare)

- Source: https://github.com/cloudflare/security-audit-skill, state `c1c8a8c`
- Licence: MIT
- Taken over: the structure by attack classes and the guided mode.
  - The structure is in the checklist of the role `security`
    (`dirigent/playbooks/software/roles/security/attack_classes.md`).
  - The guided mode was the procedure of the own review
    (`docs/security/2026-11-29-review.md`).
- The text is rewritten in our own words.

## agency-agents

- Licence: MIT, licence text in [`licenses/agency-agents.txt`](licenses/agency-agents.txt)
- Taken over: from some role descriptions the sections on identity, mission and
  critical rules, in the English original. They lie as `roles/<role>/perspective.md`
  in the playbooks, generated with `dirigent roles-import`; every file names
  source and SHA-256 in its head.
- The core of every role (`roles/<role>.md`: assignment, write area, result format) is
  own text and takes precedence over the perspective.
