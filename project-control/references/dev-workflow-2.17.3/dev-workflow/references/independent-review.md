# Independent review

The upstream runtime accepts a reviewer with the worker harness format. Each review starts a fresh process, context, report directory and review worktree. review.max_rounds caps the run. By default it equals (original tasks + preauthorized additions) × implementation attempts × 2. Revisions cannot expand it. Review time counts against the run. Block on a changed reviewer digest.

Order: worker completion → external checks → local task commit → independent specification and quality review → required human signoff → candidate integration checks → whole-branch review → final acceptance and coverage report.

Read controller context.json and produce report.json bound to commit, task, contract version and plan revision. Blocking findings require an owner, real file and line, spec or quality classification and impact. Missing reports, binding errors, process failure and source modification fail review. Schema validation does not establish correctness.

Return blockers to the owner within remaining attempts. Revalidate dependents. Preserve human signoff. List only actual checks. Fix browser, API and database checks in verification or integration_checks. Run final independent checks after final review.

Treat reproducible in-scope crashes, HTTP 5xx responses, corruption and requirement violations as blocking even if existing cases pass. Record triggering inputs, path and outcome. Distinguish reproduction from inference. Attach new counterexamples to repairs without rewriting frozen criteria. Add external checks in a new explicit run where necessary. Severity judgments can be wrong.

Keep source read-only. In the upstream native Codex configuration only the report directory was writable, with additional drift checks. Same-user processes and command harnesses do not enforce isolation. Production requires separate identities or containers and read-only mounts for control state.

If review is unavailable, preserve commits, status, reasons and evidence. Resume with retry-review --task TASK using remaining budget. Never fabricate approval.

## Avoid repeated review

Prepare changes.patch and context.json. Start task diffs at launch_base or the original baseline for older records. Cover the full branch from its baseline in final review. Preserve requirements, shared contracts, dependencies, fixed commands and results. Patches guide navigation without excluding callers.

Carry prior blockers, report summaries and hashes into repair review. Include task checks and reports in final review. Old approval does not transfer. Block on altered evidence. Keep reports, process time, input size, context and patch hashes.

Read relevant sources together and run independent baseline checks, prior counterexamples and probes for newly identified risk. Reuse unchanged passing checks. Expand for failures or gaps. Probe environment availability once and record missing verification. Never reduce capability, skip task or branch reviews, change tests or cut budgets for speed.

On reproduction write changes_requested before finishing other checks. Interrupted, cancelled or timed-out reports aid diagnosis only. Use task_owners to route dependency issues and recheck downstream work. Reject altered context or patches.

## Read-only watchdog

Since upstream 2.13 the reviewer read-tools policy extends idle deadlines only for unique successful tool completions: Codex command_execution completed with integer exit_code=0 or Claude non-error tool_result. Thoughts, heartbeats, failures and duplicate IDs do not count. Workers retain artifact monitoring. Hard timeouts, fixed tests and source checks remain. Log watchdog_policy and successful_tool_observations. Activity does not prove acceptance.

Keep partial evidence and unchanged pins after interrupted final review. A supplemental run may set review.base_commit to a verified full ancestor SHA of its base_commit to include inherited branch changes. Task review still starts at launch_base. Scope, budget and acceptance stay fixed. Report retests separately.
