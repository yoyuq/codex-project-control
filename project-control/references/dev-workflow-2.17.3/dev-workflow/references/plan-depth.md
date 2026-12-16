# Project depth and scope coverage

Use for full features and project changes. Focused fixes may use Markdown. For interactive projects use plan.json as specification, generate the plan and plan-view.json and keep progress in session.sqlite3. Build from actual requirements and plans with original citations. Users need not fill out files. Never invent confirmation.

## Input contract

- format_version: 1, name, goal, depth (focused, feature or project) and depth_reason.
- concerns lists applicable frontend, backend, data_change, access, external and operations areas. It may be empty.
- requirements_alignment follows [confirmed alignment](requirements-alignment.md). Drafts can render but cannot pass audit.
- decisions contain topic, status, answer and source. Status is answered, researched, delegated, not_applicable or open. For open include question and recommendation with empty answer. Explain exclusions and cite delegated authority. Keep separate decisions under one topic when necessary.
- Always cover outcome, scope, acceptance and autonomy. Features and projects add journeys and baseline. Projects add delivery. Map frontend to ui_states, backend to data_contract, data_change to migration, access to access_control, external to dependency_failure and operations to operation_limits. Add other topics as needed. Review actual relevance beyond structural checks.
- modules contain id, name and responsibility.
- requirements contain id, text, disposition (implement, existing, deferred or out_of_scope), basis and acceptance objects with id and text. Existing work needs an evidence list. Provide genuine scope authority and reasons for deferrals and exclusions.
- tasks contain id, short title, optional localized titles, goal, module_ids, kind (investigation, design, implementation, validation, review or delivery), depends_on, output, scope, skills, criterion_ids and verification. Investigation, design and delivery need real outputs and checks even without behavioral criteria.

Map every implement criterion to implementation. Focused and feature work can validate within implementation. Projects also need a validation task for the same criterion depending on implementation, a review task and delivery waiting for every required implementation, check and review. Use known modules and an acyclic graph. Review coarse tasks covering multiple requirements based on deliverables and recovery boundaries.

## Upstream commands

~~~text
python WORKFLOW_ROOT/scripts/workflow_depth.py audit --input TASK/plan.json
python WORKFLOW_ROOT/scripts/workflow_depth.py render --input TASK/plan.json --output TASK/plan.md
python WORKFLOW_ROOT/scripts/workflow_depth.py view --input TASK/plan.json --output TASK/plan-view.json
python WORKFLOW_ROOT/scripts/workflow_session.py init --session-dir TASK/view --input TASK/plan-view.json
~~~

Audit reports omissions, next decisions, coverage and oversized tasks. ready=false exits 2. Draft views do not authorize execution. Write new versions and record reasons. Preserve real task IDs, outputs, criterion IDs and checks. Never invent status or evidence.

Update existing sessions with add and dependencies. Preserve completed nodes and save plan changes with session patches. Never silently downgrade unfinished scope. Beyond 64 visible nodes, plan further stages with explicit entry points and all outstanding requirements.

## Delivery review

Readiness concerns structure only. Trace each requirement through criterion, implementation, evidence and actual result. Revalidate existing evidence after changes. Separate deferrals and pending human judgments. Compare against the original request. Scripts cannot authenticate user quotations, test quality or business meaning.

Overnight v2/v4 use their own pinned preparation, coverage and review formats. Do not submit the interactive schema directly. Keep small steps in cards and receipts. Create branch tasks only for independently mergeable packages.
