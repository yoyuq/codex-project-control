# One-time same-candidate reexamination of a wrong test oracle

A sealed business-examination failure stops its project lane. Genuine production
failures require a new reviewed scope/candidate. This command never overrides
a fail, deletes checks, or modifies the candidate. It supports one narrow
exception: an independently established test oracle error. For example, an
examiner assumed a fallback ran once when both the upstream implementation and
exact candidate run it twice.

The trusted local supervisor reviews actual independent reproduction evidence
and explicitly authorizes the separate oracle-reviewer task. Its acceptance
only authorizes a new full independent examiner, never a production pass.
The local-supervisor flag is an attestation within CPC's trusted operator
boundary, not OS authentication or cryptographic proof of independence.
Artifact hashes and structured run records bind bytes and claims; no software
can infer authenticity from a digest, actor name, or log text. A trusted
operator must verify actual execution, command/output correspondence and
distinct actors, and refuse fabricated evidence. CPC does not execute arbitrary
commands from evidence files. Keep trusted ledgers and supervisor commands
inaccessible to actor processes; actors submit their assigned outbox receipts.

## 1. Freeze the original checks and actual reproductions

Prepare an oracle evidence JSON with these exact fields:

- `schema: "cpc.oracle-evidence.v2"`
- `binding`: `lane, failed_job, failed_receipt_sha256, candidate_commit,
  candidate_tree, baseline_commit, baseline_tree`
- `original_checks`: one row per sealed original check:
  `id, passed, test_sha256, log_sha256, command, exit_code`. References are
  to real source and log artifacts in this bundle. Actual composite runners
  may appear more than once where distinct checks share one command/log;
  each originally failed check must reference a nonzero-exit run.
- `reproductions`: one row per originally failing check:
  `id, test_sha256, observation, baseline, candidate`.
  The original check IDs must be unique; an ambiguous original failure cannot be reopened. The two run records each contain `commit, tree, log_sha256, command,
  exit_code`. They must bind the respective Git tree, use the same
  referenced reproduction test, exit successfully, and both logs must
  contain the same literal relevant observation. A single actual combined
  harness may be referenced by both sides if it tested both exact trees and
  logged the observation; the supervisor must verify that explicitly.
- `approved_fresh_checks`: freeze the prospective full check list before
  oracle review, with `id, test_sha256, command` for each entry. Every original
  check ID must remain. Each previously passing test must preserve its exact
  test source SHA256 and exact original argv; use an isolated working directory
  with the same relative inputs rather than changing its command. Each previously failing test must
  include a different corrected UTF-8 test source. CPC generates a bounded
  actual original-to-corrected unified diff (at most 8192 bytes and 128 lines)
  and its SHA256 per failure. The oracle reviewer sees the complete approved
  manifest and correction diffs, and must establish that only the oracle is
  corrected and prior test coverage is preserved. Extra check IDs may be
  proposed before review but cannot be inserted afterwards.
- `artifacts`: entries `kind: "test" | "log", sha256, content_b64`. Include
  the actual bytes, not labels or summaries; hashes must match canonical base64
  decoded bytes. Each file is at most 196608 bytes; the total evidence JSON is
  at most 524288 bytes. Commands are bounded argv arrays of nonempty strings,
  recorded but never executed by CPC from these bundles.

The supervisor also prepares a strict proof JSON:

```json
{
  "schema": "cpc.project-reexamination.v1",
  "lane": "requirement-id",
  "failed_job": "<failed examiner job ID>",
  "failed_receipt_sha256": "<sealed canonical receipt SHA256>",
  "candidate_commit": "<full candidate Git commit>",
  "candidate_tree": "<full candidate Git tree>",
  "oracle_evidence_sha256": "<SHA256 of exact oracle evidence JSON bytes>",
  "reviewer": "independent-oracle-auditor",
  "decision": "retest_same_candidate",
  "reason": "The independently reproduced baseline establishes why the original test oracle is incorrect."
}
```

The original failure digest is the sealed canonical JSON SHA256 recorded in
the child `audit` row (`event='accepted'`, exact examiner job `item`), not
necessarily the raw exchange file digest. Canonical JSON is sorted keys,
ASCII escaped, compact separators, no non-finite numbers. The oracle evidence
hash is the actual JSON file bytes SHA256. The supervisor reason and original
failed verdict are visible on the retry cards, so avoid secrets. Evidence file
bytes remain in the private project DB. Never publish trusted databases or
exchange directories.

```sh
python cpc.py autonomy-project reexamine --state PROJECT_STATE \
  --evidence PROOF.json --oracle-evidence ORACLE-EVIDENCE.json \
  --accept-local-supervisor
```

This reserves the immutable authorization and frozen check manifest; issues an
`independent_oracle_review` card on the `reviewer` exchange in a fresh epoch.
A distinct actual reviewer must inspect the bound evidence through the trusted
host relay and reply with this exact role result:

```json
{
  "decision": "accept",
  "oracle_evidence_sha256": "<from card>",
  "check_manifest_sha256": "<from card>",
  "approved_manifest_sha256": "<from card>",
  "correction_manifest_sha256": "<from card>",
  "failed_job": "<from card>",
  "failed_checks": ["<all failing check IDs from card>"],
  "summary": "<independent audit of the evidence>"
}
```

`decision: "block"` stops the lane. Only the bound acceptance of this distinct
ticket issues a new normal examiner card in another fresh epoch. The first
sealed failure is retained without alteration.

## 2. Independently re-run full business examination

The new normal examiner must use actual candidate execution, repeat every
original check ID (same ID for a corrected oracle), and can add checks. The
trusted operator separately registers the actual fresh execution JSON:

- `schema: "cpc.reexamination-execution.v1"`
- `examiner_job, candidate_commit, candidate_tree, check_manifest_sha256,
  oracle_review_receipt_sha256, approved_manifest_sha256, correction_manifest_sha256`: copied from the exact new examiner card.
- `checks`: rows `id, passed, test_sha256, log_sha256, command, exit_code`.
  All original IDs must appear exactly once and each claimed pass must bind
  a successful command (exit zero), each failure a nonzero exit. Include any
  only the previously approved additional checks. Check IDs, test SHA256 and
  exact argv must match the pre-reviewed approved manifest without substitution.
  Include required actual test/log artifacts in `artifacts`
  with the same format and bounds as the oracle bundle. Each originally failed oracle uses the independently approved corrected test source; simply relabeling the same failing test as a passing rerun is rejected.

```sh
python cpc.py autonomy-project reexamination-evidence --state PROJECT_STATE \
  --lane REQUIREMENT_ID --evidence FRESH-EXECUTION.json --accept-local-supervisor
```

The command returns immutable `evidence_id` equal to SHA256 of the exact fresh
JSON bytes. The fresh examiner's ordinary business result must include this
`evidence_id`, match the registered check states, and report its real verdict.
Without registration a self-asserted result cannot pass. A failure still
blocks; the same lane and candidate tree cannot be reopened again. Wrong or
missing check/evidence binding, duplicate IDs, old envelope replay, and a
changed old exchange result cannot override the sealed failure. A changed old
receipt observed while reexamination is active is audited. Terminal lanes
never consume old replies.

## 3. Durability and audit

The project reserves authorization, actual evidence, and frozen manifest
before changing the child; marks the lane `reexamine_pending`. Normal
`autonomy-project run --once` reconciles after a process failure. Under the
project lock then child lock, the child advances epoch and commits an exact
oracle ticket. A restart after child commit but before parent projection
reuses the same card, without consuming actor output until reconciliation is
complete. A reserved project change cannot move the baseline before
reconciliation. Subsequent invalid actor output quarantines normally.
Independent review acceptance and fresh examiner issuance are one child
transaction; fresh execution registration is an immutable parent transaction.
Result acceptance and candidate/pipeline state are again normal child
transactions. Re-verifying existing records after restart never replaces old
receipts, generates another logical card, or creates production changes.

The accepted candidate graph carries original failure and evidence hashes,
not private raw logs. Project composition/integration examination is still
separate. Successful authorization, review, or a hash alone does not mean the
project is release-ready.
