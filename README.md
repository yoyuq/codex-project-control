# Codex Project Control

**RC54 · 2.0.0-rc.54** | Python 3.12 · Git · SQLite

A local coordination layer for long-running Codex projects. Agree on scope and acceptance criteria with one project lead. Workers inspect the code and implement changes in independent sessions. A Python coordinator issues task cards, collects receipts, runs tests and keeps a record for the next maintainer.

[Quick start](#quick-start) · [Architecture](#architecture) · [Six-round Django benchmark](#six-round-django-benchmark) · [Operator guide](GUIDE-RC54.md) · [Example plan](plan54.example.json)

> In one six-round Django maintenance trial, project sessions used **56.19% fewer tokens** with RC54, down from 1,317,730 to 577,288. Both groups passed all six rounds on the first attempt. The project leads still accounted for **23.84%** of RC54 usage, above the 20% target.

## When to use it

For a single file you can finish in one conversation, native Codex is usually simpler. RC54 is designed for work that spans multiple rounds, crosses module boundaries or changes hands.

| Project problem | How RC54 handles it | What you can inspect |
|---|---|---|
| The lead keeps repeating instructions and checking progress | Approve several rounds together. A local process waits for all lanes and runs joint acceptance checks. | Round status, test logs and retries |
| Workers repeatedly load conversation history and source files | A card includes the goal, writable paths, checks and relevant excerpts. Returning workers receive changes. New workers get fresh context. | Task tickets and active rules |
| Workers overwrite one another's edits | Check for overlapping write scopes before dispatch and verify file hashes at the end of the round. Split overlapping writes across rounds. | Changed paths, scope violations and receipts |
| An interface change breaks downstream modules | Combine declared dependencies with static imports from registered Python files and check declared regression coverage. | Dependencies, affected modules and tests |
| A new lead loses track of past agreements | Keep decision rationale, superseded decisions, ownership history and defect status. Verify versions and receipts at handoff. | Previous maintainers, active decisions and event history |

## Architecture

```mermaid
flowchart TD
    U["User"] <-->|Requirements, plans and exceptions| L["Project lead"]
    L -->|Approved plan| D["Local coordinator · flow54.py"]
    L -->|Create or resume via Codex host| W["Independent worker sessions · 1 or 2 lanes"]
    D -->|Task cards, excerpts and rule changes| W
    W -->|Scoped edits| G["Dedicated Git checkout"]
    W -->|Tickets and short receipts| D
    D -->|All lanes submitted| V["Scope checks and accept.py"]
    G --> V
    V -->|Pass or authorized retry| D
    V -->|Host escalates exceptions| L
    D --> E[("SQLite events and acceptance records")]
    E --> P["Local dashboard, module records and handoffs"]
    E -.-> Q["Optional local GGUF model"]
    Q -.->|Log classification| P
    P --> L
```

The Codex host creates sessions and selects models. The coordinator uses the approved plan to choose one or two lanes and decide when to reuse or replace a session. An optional local model helps classify short log entries. Engineering tests and version checks determine acceptance. The rules also work without a local model.

### How a round works

1. **Align.** The lead and owner agree on goals, behavior to preserve, writable files per lane and tests. Migrations, breaking changes and unconfirmed plans require review.
2. **Route.** `route` checks lanes and write conflicts. By default a worker can stay for up to three consecutive rounds. A change of responsibility, high complexity or an explicit handoff can end that period earlier.
3. **Implement.** A worker calls `exchange` to collect the first card. Subsequent calls submit a ticket and short report and wait for the next card. Workers can inspect more source code as needed.
4. **Verify.** Once every lane reports, the coordinator checks the changes and runs the project's `accept.py`. Success releases the next round. Failures trigger only the repairs authorized by the plan.
5. **Hand over.** At a round boundary, verify versions, update ownership and issue fresh tickets. Review any requirement changes outside the plan.

## Six-round Django benchmark

Both groups started from the same **Django 5.2.9** snapshot with previously accepted pagination work from two earlier versions. Each group worked in its own checkout for six rounds without resetting it. At round four, all leads and workers changed and the planned requirement for wraparound pagination took effect.

- **Native Codex** had the lead read each round, assign work, resume workers and trigger tests.
- **RC54** used local scheduling. Workers returned results and picked up new tasks in one operation, loading context as it changed.
- Each group used two successive leads and four worker sessions. Each worker participated in three rounds. All 12 project sessions used `gpt-6.3-astra` without inheriting parent conversations. Both groups had the same tasks, write scopes and acceptance program.

### Efficiency

| Metric | Native multi-agent | RC54 | Change |
|---|---:|---:|---:|
| Lead tokens, two leads | 589,535 | 137,648 | −76.65% |
| Worker tokens, four workers | 728,195 | 439,640 | −39.63% |
| **All project tokens** | **1,317,730** | **577,288** | **−56.19%** |
| Cached input tokens | 1,268,805 | 550,981 | Included above |
| Uncached input plus output | 48,925 | 26,307 | −46.23% |
| Native usage events | 77 | 36 | −53.25% |
| Lead share of project tokens | 44.74% | 23.84% | −20.90 percentage points |

Of the **740,442 tokens saved**, 451,887 came from the leads and 288,555 from workers. Measuring each role separately helps detect whether management overhead has shifted to workers.

<details>
<summary>Accounting and limitations</summary>

- Totals use cumulative native input and output per session, deduplicated by session ID and parent relationship. Cached input counts once. Reasoning tokens are not added again. Lead share divides both leads' usage by all project usage in that group.
- The two groups used 1,895,018 tokens combined. Shared development and monitoring used another 1,267,173 during the measurement window, bringing the overall total to **3,162,191**. Shared costs were counted once, outside both groups. Earlier development, later reporting and local GGUF inference were excluded.
- Native ran first, followed by RC54. This was one paired trial. Prompting, cache behavior and model variability can affect the result. Token savings do not directly predict subscription usage, cost or elapsed time.
- The trial measured execution against an existing plan. The full trial checkouts and private session logs are excluded from this repository. Local self-checks cannot reproduce the reported savings.

</details>

### Engineering quality and continuity

| Round | Delivery and verification | Native tests | RC54 tests | Skips per group |
|---|---|---:|---:|---:|
| 1 | Adjacent page lookup and current-page marker | 555 | 555 | 15 |
| 2 | Distance validation and template tags | 555 | 555 | 15 |
| 3 | Initial tests, documentation and broader regression coverage | 879 | 878 | 34 |
| 4 | Full handoff and wraparound pagination | 563 | 562 | 15 |
| 5 | Generic list views and admin integration | 563 | 562 | 15 |
| 6 | Additional regressions, documentation and final acceptance | 890 | 887 | 34 |

Counts include skips. Rounds 3 and 6 each added 316 existing regression tests. Repeated runs across rounds do not represent additional unique coverage.

| Acceptance criterion | Result |
|---|---|
| Continuous delivery | Both groups passed 6/6 rounds on the first attempt and 17/17 independent final contract checks |
| Cross-testing | Native passed all 16 tests added by RC54. RC54 passed all 19 added by native. |
| Scope | Both changed six designated paths, preserved original tests and made no out-of-scope file changes |
| Handoff and traceability | RC54 recorded 2 lead tenures, 12 work receipts, 6 joint acceptance records and 33 events |
| Workflow regression testing | 14 new RC54 checks and 339 historical checks passed in the original development environment |

Two cross-tests initially errored because the independent environment lacked a Django template backend. After configuring the backend, both directions passed without changes to the project code or frozen acceptance scripts.

**Still unverified** are multi-month maintenance, unexpected large changes of direction, automatic switching between different models, concurrent edits to one file and the full Django test matrix. This trial covered one cross-module maintenance scenario. The lead share target remains at or below 20%.

## Quick start

Use Python 3.12, Git and a local filesystem that supports hard links. The following checks run from the repository root without a model service login.

```sh
git clone https://github.com/yoyuq/codex-project-control.git
cd codex-project-control
python -B project-control/scripts/flow.py doctor
python -B checks54.py
```

### Connect your project

1. Prepare a clean, dedicated Git checkout. Create a separate state directory outside the checkout.
2. Adapt the [example plan](plan54.example.json) to create `plan.json` in the state directory. Replace the absolute project path, baseline commit, modules, tasks, dependencies and test coverage. The example is specific to Django.
3. Provide a reviewed `accept.py` in the state directory. It receives the absolute project path and one-based round number and must exit with code 0 on success. Set `confirmed` to `true` only after reviewing the entire plan.
4. Start the coordinator from this repository's root. Replace the state path below with your own.

```powershell
$engine = 'project-control/scripts/flow54.py'
$state = 'D:/state/my-project'
python -B $engine $state start
python -B $engine $state route
python -B $engine $state drive
```

Run `start` once to initialize. While `drive` waits for workers, use the host to create an independent native session for each lane shown by `route`. Follow the [RC54 operator guide](GUIDE-RC54.md) for `exchange`, handoff and final `verify`.

> **Trust boundary.** `accept.py` runs with your user permissions. Use trusted projects and reviewed scripts. Scope checks cannot prevent writes outside the project or prove who made each change in a shared directory. Add dynamic dependencies manually and verify that tests assert what their `covers` declarations promise.

> **Existing projects.** Earlier builds may bind approvals to script hashes or localized state values. Keep the original checkout and state together for active rounds. Review a separate copy before adopting this English edition. Do not edit signed records in place.

## Inspect project status

State lives in your local state directory. Use `render` to refresh the dashboard snapshot.

| File | What to look for |
|---|---|
| `progress.html`, `progress.md` | Progress by module, owner and event, with results for each round |
| `architecture.json` | Module paths, dependencies, previous maintainers, decisions and versions |
| `events.db` | Task tickets, acceptance records, handoffs and recovery events |
| `brief.json` | Handoff summary. The current card and active decisions govern execution. |

[Skill entry point](project-control/SKILL.md) · [Coordinator](project-control/scripts/flow54.py) · [State and acceptance engine](project-control/scripts/long48.py) · [Offline checks](checks54.py) · [Reference license](project-control/references/dev-workflow-2.17.3/LICENSE)

Optional model weights, machine-specific configuration and historical integration fixtures are excluded.
