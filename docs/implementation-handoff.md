# Host implementation preflight

This is a **no-apply, provider-only checkpoint**, not a write authorization or launcher. Use only an isolated, trusted, disposable host-lab checkout. Do not point it at a user working copy.

1. Generate a pinned cross request and independently review it using the existing read-only intake gate. This still grants no writes.
2. Make a separate `cpc.implementation-contract.v1` envelope, binding request, proposal, source review, committed source, interface/version and the directional provider/consumer roles. Each role gives one production path from the distinct approved anchors, optional read paths, and explicit pre-existing approved test paths. An independent `cpc.implementation-contract-review.v1` must bind its exact canonical digest.
3. Supply a separate `cpc.disposable-host-lab-policy.v1` envelope, bound to both digests, exact base commit and tree, canonical checkout-root digest, and exact path union. Its decision is `approve_projection_and_candidate_receipts_only`, not user account, filesystem, launcher or write authorization. Its host approver label must differ from the contract reviewer label. The CLI verifies linkage but does not authenticate either actor.
4. `python -m roadmap.cpc_run implementation-open --repo <copy> --state <fresh-outside-source-dir> --packet <intake.json> --proposal <proposal.json> --review <review.json> --contract <contract.json> --contract-review <contract-review.json> --policy <policy.json>` emits only the provider card and its bounded base64 Git-blob projection. These bytes may contain source. Keep them private and transmit only to a confirmed authorized host actor. File rules and a small secret pattern veto do not constitute general secret detection.
5. Only a trusted host that independently observed the event may supply the actor and event options to `implementation-receive --repo <copy> --state <dir> --input <event.json> --observed-sender <actor> --observed-event <event>`. A claim and attestation are distinct. The host must already have imported the candidate Git object through its own verified process, without changing the pinned working tree. The attestation checks the raw single parent, exact tree, and one existing regular same-mode approved Python source modification. It does not apply that source, run anything, or admit tests. No model-supplied command is executed.
6. `implementation-status` / `implementation-audit` with `--state <dir>` read the SQLite checkpoint. Repeated, stale, or foreign claims/results cannot advance it; a matching `uncertain` event quarantines the attempt permanently. The product does not authenticate platform identity, certify the host's external OS isolation or release a consumer. Independent, guarded local apply/test and exact rebinding of a consumer to the verified provider revision are still required for a future implementation path.

Treat all CLI inputs, the local object database and state directory as trusted host infrastructure. Hashes identify exact records, not identity, consent, signatures or platform approval.

## Optional provider-only guarded projection

The original preflight still grants no writes. After its candidate is attested,
`implementation-apply-provider --repo <copy> --state <dir> --policy <new.json>`
requires a separate `cpc.disposable-provider-apply-policy.v1` binding the trial,
offer, contract, preflight policy, exact source and candidate commits/trees and
one previously approved path. Its fixed profile is `python-ast-exact-projection-v1`
and decision `apply_disposable_projection_only`. A host actor other than the
provider attests this separate policy; these are trusted host inputs, not
authenticated platform or account approvals.

A one-time pending checkpoint is committed before creation or guarded mutation
of a fresh projection. The pinned input is never changed. The existing
Bubblewrap guard is used for one pre-existing approved file. The executable
and script are fixed, and candidate bytes are data, never executed; no
worker-supplied command, socket operation, package import, or build hooks are
used. Validation independently checks exact projected bytes and Python syntax
in read-only guard invocations, both before and after. These are structural
checks, not upstream/feature/business tests. Any failure or uncertainty blocks
further apply and consumer release; a pending attempt is never restarted.

A distinct trusted host observer can then send
`implementation-release-consumer --repo <copy> --state <dir> --input <receipt.json> --observed-sender <reviewer> --observed-event <event>`.
Its `cpc.independent-provider-validation.v1` record binds trial, provider offer,
provider commit/tree, fixed profile, fixed validation digest, observer and event;
use verdict `accept_fixed_validation_only`. The observer must differ from the
provider worker and apply-policy actor. The CLI rechecks the projection and
canonical provider tree and emits a new **read-only** consumer card, at the
verified changed revision, without authorization or launch. The old provider
card is not a valid consumer ticket.

### Explicit host-only consumer closure

The readonly rebound remains non-executable. To proceed in a disposable lab,
the host runs these commands in order; each command takes `--repo`, `--state`,
`--input`, `--observed-sender` and `--observed-event`. Senders and events are
supplied by a trusted host adapter, not authenticated by the workflow.

1. `implementation-consumer-authorize`: supply
   `cpc.consumer-approve-candidate-only.v1` with the prior rebound's
   `trial_id, offer_id, commit, tree, path, provider_review`, named `worker`,
   and observed `actor, event_id`. Use the rebound's `source_commit`,
   `source_tree`, `proposed_path` and `independent_receipt_id` for these fields.
   The new offer allows authoring a candidate object only, not applying it.
2. `implementation-consumer-receive`: supply `cpc.consumer-candidate.v1`
   with `trial_id, offer_id, actor, event_id, candidate`. Use the new work
   offer ID and worker. The candidate contains
   `commit, tree, base, base_tree, changed_paths`; exactly one same-mode
   modification to the existing approved file, with the verified provider
   commit as its sole parent. Host supplies the Git object; CPC does not
   fetch remote objects or launch the worker.
3. `implementation-consumer-apply`: supply a separate
   `cpc.consumer-approve-disposable-apply.v1` with work offer
   `trial_id, offer_id, scope_receipt`, candidate `commit, tree`,
   exact `path`, fixed `profile` (`python-ast-exact-projection-v1`), and
   observed `actor, event_id`. It can apply once in a separate bounded
   projection, never the original repository. Uncertain or failed work
   cannot be replayed.
4. `implementation-consumer-settle`: an independent observer supplies
   `cpc.consumer-accept-fixed-validation-only.v1` with
   `trial_id, offer_id, commit, tree, validation_id, actor, event_id`.
   This compares the disposable union of the approved provider and consumer
   files with the final Git candidate, binds its digest and records the
   independent receipt. `implementation-status` and `implementation-audit`
   show the stage and receipts. No graph is exported from this limited scope.

Each document also needs its `schema` field. This is structural AST and
Git/content evidence, not business test execution, native dispatch, whole
repository verification, publication, or production permission.

#### Bounded larger Git blobs

Default apply policy retains its 48,000-byte JSON argument ceiling. Either
explicit provider or consumer apply approval can add
`"transfer":"bounded-stdin-v1"` to use a raw pipe inside the same guarded
process and lease. The approved exact file remains the only writable mount.
The fixed write program verifies the byte cap and pin-derived payload digest
before writing; it never imports the target file or echoes input. The existing
96,000-byte per-blob and 200,000-byte combined projection limits still apply.
The transfer alternative is part of the hashed approval and non-replay rule.
