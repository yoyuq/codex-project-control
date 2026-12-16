# Progress and recovery

Save module breakdown and plans per upstream planning.md, including brief plans for small edits. Add state.md only for multiple stages, cross-session work or handoff. Small tasks can record results in the existing plan and chat.

For ordinary upstream workflows use view/session.sqlite3 per session-view.md as the common source for graph and node state. Avoid duplicate status tables. Reserve state.md for sources, decisions, environment and recovery.

## Location

Update the existing task or issue record first. Otherwise use .workflows/TASK/state.md, one directory per task. Check identity and avoid overwriting namesakes. If the project disallows auxiliary files or is read-only, use an authorized working directory and disclose the location. Do not independently alter Git ignores, global instructions or hooks.

## Contents

- Goal and endpoint: root, request, scope, criteria, current endpoint, requirements_alignment confirmation source and versioned module and plan locations.
- Context: branch or worktree, current stage and recovery constraints.
- Progress: plan task and module IDs, goals, dependencies, owners, and pending, active, done or blocked status.
- Evidence: commands, directories, pass/fail/not run, summary, revision and log paths.
- Decisions: consequential business and technical choices, confirmed scope and questions for the user.
- Next action: blocker, minimum recovery information and concrete step.

For overnight work include mode, prepared tasks, decisions, skill versions and digests, run ID, branch commits, limits and actual usage. Follow overnight.md. A draft is not ready. Task files cannot authorize external operations.

Minimize records and omit transcripts and secrets. Mark completion only after acceptance. Distinguish implemented work with blocked verification from completed work.

## Resume

1. Confirm project and task identity. Read alignment, module list, plan and progress. Reuse confirmed goals and clarify ambiguous continuations.
2. Inspect branch, worktree, code and recent changes. Current instructions and files take precedence over notes.
3. Revalidate affected prerequisites after code, environment or dependency changes.
4. Continue the first authorized unfinished task whose dependencies are ready.
5. Update at milestones, blockers and handoff. Report results, evidence and remaining work.

State provides context, never scheduling authority. Upstream memory.md describes checkpoint.json as the structured source and Markdown as a view. See agent-loop.md for sequencing. With workflow_runner.py use run-dir/state.json exclusively. Follow runner.md for cancellation and partial recovery without resetting attempts or budgets.
