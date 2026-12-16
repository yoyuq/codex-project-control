# Align requirements before execution

Start new goals with the [bundled grill-me guide](modules/grill-me/guide.md). Review existing discussion and code first. Investigate verifiable facts directly.

## Choose depth

For a focused fix, cover affected behavior. For a feature, follow one complete journey and its errors. For a project, trace all promised journeys, baseline gaps, interfaces, compatibility and delivery. Running in the current session does not reduce scope.

Resolve decisions that affect implementation: outcome, use cases, inclusions, exclusions, observable acceptance, discretion and escalation. For automatic runs specify budget, stop conditions and delivery endpoint. Ask one consequential question at a time with a recommendation and tradeoffs, in dependency order. Stop when decisions are resolved, regardless of question count.

## Project interview

Use code and specifications to create a record for each applicable topic. Include an answer and source or the next action.

| Topic | Resolve |
| --- | --- |
| Outcome and baseline | Who has the problem, reusable behavior, gaps and success |
| Journeys | Roles, entry, action, result, priority and endpoint |
| Scope | Implemented now, already satisfied, deferred or excluded with actual authority |
| UI | Loading, empty, error, permissions, save, undo and viewports |
| Data and services | Owners, fields, validation, contracts, migration and recovery |
| Access and dependencies | Identity, roles, external failures, retries and duplication |
| Quality and operations | Performance, privacy, accessibility, environment and observability limits |
| Acceptance and autonomy | Examples, automation, human judgment, budgets and stop conditions |

Classify decisions as answered (real message or specification), researched (technical evidence), open (business choice with recommendation), delegated (authorized reversible detail), or not applicable (reason). Keep investigating facts. Never dismiss business decisions as implementation details or substitute a minimum version for a complete goal.

Close only when topics have evidence, key questions are resolved and each concern has scope and acceptance. A generic yes, a diagram or a question count is insufficient. See [Plan depth](plan-depth.md).

## Confirmation and implementation

For automatic feature PRs inspect the repository and split by user value. Define success, failure boundaries, dependencies and tests per feature. Verify remote, baseline, CI, permission for child merges and ordinary reverts, and the delivery endpoint. Merging the working branch to baseline is separately authorized. See the upstream feature-prs.md guide.

Summarize goal, scope, acceptance, constraints and automation boundaries. Preserve exact confirmation and source. Reuse equally specific approval. Respect discussion-only or planning-only requests. Small changes may need one sentence. Proceed through planning, implementation, verification and reflection within authorized scope.

## Alignment record

Prefer one record at the start of the existing plan or .workflows/TASK/requirements.md. Reference it from revisions. Automated plans pin requirements_alignment with the plan digest. The upstream template is a draft.

- method: grill-me. mode: interview, reuse or user_requested_skip.
- status: confirmed only after genuine confirmation. Otherwise draft.
- goal, scope, acceptance and autonomy describe objectives, boundaries, criteria, discretion and delivery limits.
- user_confirmation.reference and quote identify the original message or user-owned specification and exact wording.
- open_questions must be empty before automatic execution. Never delete unresolved items to pass checks.
- For reuse include reused_from for the same goal. Skip the interview only on explicit instruction and preserve the quote. General discretion is not a standing waiver.

Scripts verify structure, status and unresolved questions. They cannot authenticate a quote or validate semantic alignment. The initiator checks original sources. Do not fabricate approval or infer permission to push, deploy or spend.

## Resume and change

Reuse confirmed records for continuations and child tasks after checking scope and version. Recover missing records from real discussions. Test results do not imply confirmation.

When experience goals, data meaning, scope or acceptance change, pause affected work and ask only about new decisions. Continue unaffected authorized work. Keep reversible refactors and budgeted repairs autonomous. If answers are unavailable, record the question and recommendation and keep affected work blocked. Preserve prior snapshots.

Upstream 2.3 requires alignment. Version 2.4 keeps serial v4 and coordinated v2 plans with coverage and human replies. Replay historical snapshots with their pinned versions. Rebuild migrations from actual confirmation. For v2 supplemental replies and signoff within one snapshot, see upstream human-resume.md.
