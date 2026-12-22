# Raw business requirement intake

The same CLI accepts a natural-language brief with a pinned local Git repository,
without a list of module directories, role assignments, test commands or patches.

```bash
python -B -m roadmap.cpc_run intake --repo /path/to/repo \
  --commit 0123456789abcdef0123456789abcdef01234567 \
  --brief 'State the desired behavior and what must not change' > page1.json
python -B -m roadmap.cpc_run intake-check --repo /path/to/repo --packet page1.json
# Further pages: use the original nonce and the indicated next_page.
```

A page describes only committed, permitted Python structural evidence, not code
execution, trusted documentation or a full-repository semantic map. Files over
read/parse budgets and unsupported language/asset counts remain unknown;
permissions-protected names are omitted, not exposed. Git working-tree
contents, symlinks/submodules, source literal values and repository instructions
are not ingested. Path/symbol matching only orders evidence; it does not assign
owners. The request ID covers schema, brief, pinned tree digest, nonce and evidence
set. The packet ID binds page and payload. The nonce is a correlation value,
not a secret or a signature.

A planner and an independent reviewer can use their own transport. A proposal
has `request_id, packet_ids, decision, anchors, reason`: ordered packet IDs
(page order), `single`/one anchor, `cross`/two different source paths, or
`abstain`/no anchors. A reviewer provides `request_id, proposal_id, verdict,
reason`, where proposal ID is SHA-256 of key-sorted compact ASCII JSON.
`intake-gate --repo … --packet page1.json [--packet …] --proposal … --review …`
verifies exact pinned evidence and response binding. The output is a read-only
candidate, not a verified interface contract or a write ticket. This command
does not authenticate its caller as an independent reviewer or start agents.

The original `prepare/validate/gate/run` meaning is unchanged. `run` still
requires independently reviewed legacy plans, explicit backend and real patches;
it does not consume a raw intake packet as authority or fall back from Dot
native dispatch to a local process. This change adds no automatic model launch.
