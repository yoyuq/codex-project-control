# Interrupt one pending project-owned actor

A project-managed lane has an exclusive owner and cannot be advanced by the
standalone `autonomy-interrupt` command. A trusted local supervisor can
interrupt one pending planner, reviewer, implementer, examiner, or oracle
reviewer when the host attempt actually became unavailable, without reopening a
completed business failure.

```sh
python cpc.py autonomy-project interrupt --state PROJECT_STATE \
  --lane REQUIREMENT_ID --job EXPECTED_JOB --role EXPECTED_ROLE \
  --epoch EXPECTED_EPOCH --reason "Observed host interruption before a result" \
  --accept-local-supervisor
```

The lane, exact outstanding card ID, role, epoch, reviewed candidate commit/tree
(if any), base revision/tree and local operator reason must match the current
project and child state. A sealed pass or fail, quarantined/held lane, prior
retired card, changed baseline, foreign child, or missing authorization is not
eligible. In particular, a sealed business failure cannot use this command to
bypass the separate strict oracle reexamination protocol. The supervisor flag
is an attestation inside the existing trusted local operator boundary, not OS
identity authentication.

If the reexamination supervisor already registered immutable actual execution
evidence on this ticket, interruption is refused even before a result arrives:
consume the examination verdict normally instead of discarding completed tests.
The project lock serializes registration and interruption; once the reservation
is active, fresh-execution registration must wait for reconciliation.
If a result path is already present before reservation, interruption is refused
even if the file is invalid. Let the normal gate consume or quarantine it. If a
result appears between reservation and the child transition's final observation,
the interruption cancels while preserving the old pending ticket, no epoch
advance. The next ordinary step evaluates the receipt. An actor which publishes
after that observation/retirement boundary is late: its old ticket is retired,
its original result is never accepted, and an observed late receipt is audited.
The model host is not forcibly killed by this command.

The project first durably records the authorization (one per old ticket) and
marks `interrupt_pending`. With project lock followed by child lock, it
atomically retires the old pending card, advances the same revision's epoch and
issues exactly the same role, kind and immutable payload using a fresh ticket.
No production candidate or previous accepted receipt is changed. A process
failure after child commit but before project projection is reconciled by
`autonomy-project run --once`: the same new card (or recorded cancellation) is
validated and reused before any new actor output is consumed. Different
requests for the same old ticket are rejected; an exact current duplicate
returns the existing outcome without generating another card. A duplicate
after a later interruption changes the current reservation is stale. Project
baseline changes cannot interleave with a reserved transition. Late/stale
output bound to a new ticket with an old envelope is rejected normally.

The private journal and child audit retain the authorization and issued/
cancelled outcome; the lane projection exposes only IDs, epochs and status.
The new ticket still requires the ordinary role-specific receipt and all
existing semantic and candidate gates. This mechanism does not prove native
automatic dispatch or physical process cancellation; any external host
activation remains the operator's responsibility.
