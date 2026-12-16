---
name: backend-development
description: Implement or repair server APIs, business rules, migrations and background jobs using the existing stack. Deliver contracts and repeatable checks. Excludes frontend-only work, architecture discussions and production operations.
---

# Backend development

Use this guide within the workflow or via $backend-development. Select technology from the project.

## Establish facts

Read instructions, manifests, locks, entry points, domain modules, migrations and tests. Record actual framework versions, run commands, verification and test dependencies. Follow existing structure. For new projects clarify missing technology and business decisions. Reuse grill-me results. Block unresolved critical choices during unattended work.

## Define behavior

- Determine inputs, outputs, errors, permissions and persistence from callers and acceptance. Update only affected OpenAPI documents, schemas or types.
- Preserve compatibility where possible. Identify affected clients and migration steps before changing contracts. Update downstream consumers.
- Separate domain logic from transport and storage using existing boundaries. Avoid unnecessary services or frameworks.

## Implement relevant safeguards

- Validate input and resource access on the server. Authentication and authorization are distinct. Hidden controls and client roles are insufficient.
- Define transactions, constraints and post-failure state. Handle duplicate requests, redelivery and callbacks with domain-specific idempotency and deduplication.
- Use project migrations. Verify old data, constraints and rollback or forward recovery on isolated fixtures. Writing a migration does not authorize production execution.
- Bound timeouts and retries. Separate permanent and transient failures. Isolate third-party writes and paid calls. Identify simulated checks.
- Follow existing error semantics. Log necessary diagnostic details without credentials or sensitive payloads. Never disguise failure as success.
- Follow pagination and capacity limits. Check for unbounded queries, N+1 behavior and leaks. Measure performance claims.

Consult official documentation matching installed versions for uncertain APIs.

## Verify and deliver

Select relevant [verification checks](references/verification.md). Prefer behavioral tests before new rules or defect fixes. Use tdd when interface and scope are established.

Run a focused baseline and identify prior failures. Check affected tests, builds, static analysis, contracts and failure paths afterward. Fix introduced defects and avoid unrelated expansion.

Report behavior, interface and data changes, actual evidence and gaps. For full-stack work provide usable API details and verify integration. Production changes require separate authorization.
