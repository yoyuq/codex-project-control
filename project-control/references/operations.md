# Single-project protocol · RC2

Historical managed workflow. Follow the [current transport rules](current.md) when they differ. Run Python 3.12 with `-B -X utf8 scripts/flow.py --root ABSOLUTE_PROJECT_PATH` from outside the Skill directory. The database binds to the root. Moving a project does not transfer control. See [Capabilities](rc.md).

## Register and inspect

- `init TITLE LEAD_SESSION MODEL OWNER_PUBLIC_KEY` accepts Unknown for unknown identity labels. Keep .control private. It contains metadata and backups.
- status and view check source and candidate fingerprints. Open .control/views/index.html or run serve 8877 for read-only access on 127.0.0.1. Refresh after external edits.
- `fact ID DESCRIPTION FILE1,FILE2` registers evidence. The lead verifies meaning. Scripts detect changes only. Reference IDs in facts. Load necessary facts only and leave unknowns open.
- `pref KEY VALUE project|next|revoke` records confirmed preferences. next applies to the next plan. Pause and resubmit to change active work. Exclude sensitive data, global preferences and transcripts.
- check PLAN and route PLAN validate only. plan PLAN supersedes the current draft and awaits approval. Align the goal before writing. Pause active work and explain how to isolate late receipts.

## Divide work

Use [sample.json](sample.json). Map requirements faithfully, list global IDs in hard and have tasks reference IDs. Verify expanded text against the original. IDs cannot catch omissions, reversals or invented sources. Use exact relative paths for reads and writes. Tests belong in reads, outside all writes. Use deps and contracts for ordering. Serialize conflicting files or contracts. Default to sequential execution with at most two approved parallel tasks. Pass verified upstream versions to dependent tasks.

Use small=true for one focused edit. Diagnose unknown causes read-only before implementation. Split by deliverable and check the critical path if dependencies are unclear. Risk values are Ordinary, Migration, Breaking and High. The last three require review, rollback and human=true. Obtain separate approval for independent review. Use default unless a specified model is available and disclosed. Base suggestions on accepted costs and rework. Do not switch without samples. Record actual model receipts.

Inline delivery supplies a read-only worker with a card and listed sources and tests. Limits are 24,576 source JSON characters and 2,400 card characters. Use trusted text eligible for subscription processing without secrets. Legacy workspace delivery was experimental. Do not assume isolation without verification. Disable automatic resume and redispatch. At most one approved failure retry per round. Revise for blockers and conflicts. Budgets stop new launches only.

## Authorize and deliver

- `approve DIGEST OWNER_SIGNATURE` verifies the full request approve payload with the pinned Ed25519 key. Never sign on the user's behalf. Approval alone does not dispatch.
- Legacy `run TASK DIGEST TERM` used a temporary subscription worker. For NEED_CONTEXT provide missing evidence only. Freeze CONFLICT, isolate RISK, compare BETTER_OPTION tradeoffs and verify recovery conditions for BLOCKED. Reconfirm new scope.
- pause prevents new claims without stopping active processes. Archive late results. Inspect native sessions after failures or missing receipts before any retry. `takeover OLD_TERM NEW_ID MODEL SIGNATURE` increments the term without expanding permission.
- `verify TICKET TERM` checks diffs and trusted tests. Restricted Node file access does not remove the need to trust code. `finish DIGEST TERM` assembles and tests candidates. If human=true, await actual feedback before `experience DIGEST SIGNATURE TERM`. Candidates stay in .control/candidates. Pending or expired work is not delivered.
- audit FILE accepts rows with session, seq, usage and optional category. Start seq at 0 with a known baseline. Track cumulative input_tokens, output_tokens and cached_input_tokens. Leave gaps unknown. Account separately for the main conversation, external work and agents. Do not infer subscription balance.

## Diagnosis and scheduling

- facts lists sources and fingerprint confidence. impact PATH1,PATH2 lists tasks, declared dependents and evidence. Inspect entry points, tests and unplanned modules at onboarding.
- history L0 through L3 reports accepted same-project single-model samples, medians and retries. Three samples permit display only.
- grade KEY ANSWERS compares exact values by ID. Freeze kind, answer and source independently. Kinds are Critical, Ordinary, Unknown and Invalidated. Empty groups are unknown. Exact matching does not assess free-form judgment.
- parallel=2 requires isolated inline copies. reserve estimates per-task usage. allowedModels restricts auto selection. Historically deep used gpt-6.3-astra and standard preferred gpt-6.2-sol. Inspect allocation before approval. Never silently substitute models.
- wave DIGEST TERM claims one ready batch. Wait for all returns, verify each and invoke wave separately for the next batch. No undeclared roles. Check status on refusal.
- handoff TERM NEW_SESSION MODEL KEY_JSON ANSWERS_JSON SIGNATURE requires a critical question and passing every represented category. Rotate only after passing. Emergency takeover requires manual authorization.
- Dedicated trials metered planning and handoff separately. Ordinary Skill use does not automatically reopen or account for outer conversations. No background cancellation, external calls or automatic migration.

## Small responses

brief and status return summaries. delta CURSOR returns only a marker if unchanged and refreshes goals on term or round change. Generate summaries at phase boundaries. Refresh with view.
Legacy inline workers disabled apps, plugins, shell_tool and multi_agent for that process only. rewrite must be a subset of writes and cannot bypass path checks. revision JSON drafts goal, stop, tasks (result and ac) and requirements. Replan and reapprove.
gate DIGEST TERM checks pending candidates. Legacy cycle combined dispatch and tests only for separately approved, trustedGate=true, ordinary inline work on trusted isolated machines. No automatic retry, new round, human bypass or inference about deployment.

## Traceability

- impact returns current dependencies, accepted cumulative merges and suggested retests, plus review hints. Scans cover registered writes up to 256 KiB each. Static references and shared /api/ strings are hints only. Dynamic paths and external services may be missed. Return paths only.
- links maps stable contract IDs to provider, consumers, rule and tests. New contracts require provider participation. Reference IDs in contracts. Consumers depend on providers in the same round. Include contract checks across participating tasks. Inherit accepted contracts in approval digests and relevant cards. Names without links lack these protections. Never silently transfer providers or file ownership. Contract changes require high-risk decision, review, rollback and human approval. The lead checks semantics.
- `{"factScope":{"UX":["T2"]}}` scopes a registered fact included in facts. Default scope is global. Check all fingerprints. Never hide global rules. Replan for changes to requirements, scope or risk.
- trace accepts exact round, requirement, module, contract, task, session, ticket or file IDs. Inspect plan hash, leads at submission and dispatch, actual model, reconciled usage, evidence and event numbers. changes holds verified before/after hashes. Blank means unproven. Treat SQLite as authoritative. Regenerate Markdown with view.
- decision and incident each accept up to 500 sanitized characters for rationale, incident IDs and troubleshooting references. Keep raw production logs, credentials and conversations out of project data.

## Keys and versions

Use a separate FLOW_TOKEN of 32 random bytes in lowercase hexadecimal. Keep it outside prompts, logs and projects. Bind the public key in a trusted environment. The owner alone controls owner.py, private key and passphrase. request supports approve, experience, integrate, discard and rollback. Signatures bind action, project, plan, term and version state. Use transfer-request for handoff. Keys cannot identify the chat sender. Trust the scripts and database.

- Default integration is candidate. Use integrate DIGEST TERM plan only with explicit signed workspace approval. Otherwise supply an integration signature. Replace only writes. Acceptance, merge, Git commit and deployment are distinct. discard DIGEST TERM SIGNATURE ends pending candidates without resolving workspace discrepancies.
- rollback DIGEST TERM SIGNATURE restores the latest merged version and removes matching new files. recover DIGEST TERM complete continues interrupted operations. Use abort to restore the prior state. Suspend development until recovery completes. Never force external conflicts.
- A new lead generates a fresh FLOW_TOKEN in a separate process. Sign transfer-request NEW_ID MODEL after checking next.cap, project and predecessor. Use handoff normally and takeover for recovery. Old credentials allow only late reports for original tickets. Check diffs and adopt TICKET DIGEST TERM upstream first, then verify TICKET TERM. Repeat pending experience checks. Merge or discard outstanding final candidates.
- There is no global workspace lock. Reserve exclusive writes and compare external edits with registered versions. Terms and signatures do not isolate processes. Never share private keys with a model or upload .control.
