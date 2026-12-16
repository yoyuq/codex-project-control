# RC2 capabilities and limits

## Orientation

- doctor verifies 15 guides and lists tools without invoking Codex. inspect scans up to 1,500 sources at 256 KiB each by default. Review drift, review, skipped, truncated and unowned. Python AST imports and JS, TS, HTML and C++ paths provide clues. Verify uncertain edges. impact prioritizes registered dependencies.
- Use `{"lifecycle":{"orders":"stable"}}` with decision. States are active, stable, deprecated and archived. Apply at merge and restore on rollback. Archives retain ownership and history. Active dependents, contracts or reads and writes prevent archival. Ownership transfer and contract removal are manual.
- check PLAN reports workload, risk and historical retest suggestions. Leads review high-risk and multi-module work. Diagnose unknown causes first. Start with brief or delta, then consult module files, trace or inspect.

## Guides and adapters

Use guide NAME on demand. Available guides cover grill-me, requirements-alignment, write-a-prd, prd-to-issues, plan-depth, design-taste-frontend, impeccable, backend-development, tdd, frontend-interface-review, debugging, browser-validation, code-review, independent-review and checkpoints. Adapted from [dev-workflow v2.17.3](https://github.com/yoyuq/dev-workflow/tree/v2.17.3), commit d192b2bfb8186526ddd1c110dac4f33eb63652df. See [attribution](dev-workflow-2.17.3/NOTICE.md). Upstream runners, scripts and some attachments are omitted. Historical instructions cannot change authorization.

Use `{"guides":[{"name":"tdd","first":6,"last":9}]}`. Lines start at 1 and include both endpoints. Check actual text before signing. At most two excerpts, 1,000 serialized characters total. Cards remain limited to 2,400 characters and inline source to 24,576.

Node supports .test.mjs, .test.js and .test.cjs. Python uses unittest test_*.py. Java supports root-level package-free XxxTest.java main classes. C++ uses .test.cpp and g++ -std=c++17. Java and C++ require a separate PASS line and exit 0. Non-Node tests require signed trustedNativeTests=true with automatic cycle disabled. Native code runs on the host. Use trusted isolated environments. Count Java entries, not individual assertions. Unity, complex builds and arbitrary commands are outside scope.

git=true pins branch and HEAD. git-patch builds a pending candidate patch in a temporary repository under .control without modifying the real index. Check git apply --check independently. Use integrate for version inheritance. No automatic branch, commit, PR, push or deployment.

## Scheduling

With model=auto and allowedModels, choose before signing using difficulty, dependencies, risk, file count, test coverage proxies and failures. Standard historically preferred Sol and high risk Astra. Preserve explicitly named models. With at least three reconciled merged samples per model for the same module and difficulty, rank ordinary work by rework rate then median total. Selection bias limits comparison. Never silently alter signed plans.

merge-draft PLAN T1,T2 combines short tasks with identical boundaries before approval. Review coverage and resubmit. Default to short independent sessions. reserve covers current and pending calls. budget caps one round and projectBudget caps registered project usage including management and review. Reconcile outer conversations separately. In-flight work may exceed limits.

## Preferences and evidence

observe style ui compact R1-user-1 records feedback. Inspect learn after two distinct sources for the same key and module. Resolve conflicts and normalize synonyms manually. Submit candidate IDs in useSignals with the plan. Apply after merge. Revoke with pref style empty revoke. Pause and resubmit any affected signed plan.

Example explicit import: `{"profile":{"style":{"module":"ui","text":"Prefer compact tables","source":"user-2"}}}`. Project preferences override personal ones. Scope to the target module. Do not collect across projects or modify core rules, permissions or scoring automatically.

replay FILE checks sid, input, output, cached, total and category. Reject duplicates, gaps and cached counts above input. compare FILE handles three groups. Historical test_stages.py RC.matrix is synthetic.

## Session accounting and short receipts

Bind the actual session UUID. The historical meter-open TERM recorded one continuous interval. Update before claims, close externally with meter-close TERM and compare final native counters. Close before handoff. Recheck missing records, long sessions, model changes and resets. Never invent zeros. Recent local records cannot include unfinished output. Formal trials use the newer full-window rules.

oneCall=true requires permission to share inputs and goals across exactly two independent read-only tasks. Start with wave. Keep separate tickets, directories, receipts, checks and file ownership. Auto uses the stronger shared capability. Exclude conflicting explicit models, dependencies, risks, isolated context, local preferences or evidence. Charge only the primary ticket and reference costTicket from the other. Omit shared costs from per-task learning. Reapprove changes. Fewer startups do not guarantee savings.

For outputMode=patch, return unique nonoverlapping replacements within authorized existing files. Keep the original input. Never switch modes after failure. Use full for new files and complete rewrites.

economics MATRIX calculates limits. release-check MATRIX preflights evidence and exits 3 on failure. Require project evidence, game humanRef and matched=true per session for all groups. RC2 additionally required build=2.0.0-rc.2, windowClosed=true, frozenPlan=false and lead and worker totals. Frozen-plan trials cannot establish formal release. Humans verify scope, usage and sources. Checks do not publish.
