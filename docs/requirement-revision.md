# Read-only revision loop for blocked plans

This shipped interface resumes an independently reviewed BLOCK from
`intake-gate` without changing the old intake or guarded execution interfaces.

1. `intake-revision-open --repo REPO --state OUTSIDE_REPO --packet PAGE --proposal OLD --review BLOCK`
   validates the historical packet, proposal and review; issues a bounded
   successor request. The original code is not executed. Git object access is
   pinned to cited permitted production Python, up to two local import hops,
   14 files, and fixed byte/evidence ceilings. Literal values are not emitted;
   recognized repository-local registry module *names* are shown as
   declarations only. Imports and call shapes are not runtime proofs.
2. An external planner receives the JSON request and replies with
   `revision_id,decision,anchors,reason`; decision single/cross/abstain requires
   one/two/zero source anchors from this exact context. Submit it with
   `intake-revision-propose --state STATE --input REPLY --actor LABEL`.
3. Another external reviewer returns `revision_id,proposal_id,verdict,reason`
   with accept/block. Submit via
   `intake-revision-review --state STATE --input REVIEW --actor OTHER_LABEL`.
   An accept yields a reviewed read-only candidate. A block issues a fresh
   revision commitment with feedback, up to three rounds; after exhaustion
   there is no plan. The state persists across CLI processes.
4. `intake-revision-issue --state STATE` rereads the outstanding request,
   and `intake-revision-status --state STATE` shows its event history. Stale
   replies, repeats, wrong proposals, and presenting the planner's same actor
   label as reviewer are rejected.

The SQLite ledger is local trusted state, not a role authentication service.
Actor labels are only assertions from the host; changing a label does not
prove independently controlled identity. The CLI does not call models, assign
workers or authorize writing. An actual Dot supervisor may forward the
requests and returns; that is manual host routing, not native dispatch.
