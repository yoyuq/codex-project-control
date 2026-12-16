# Local scheduling and human decisions

One lead aligns requirements, decomposes work, reviews architecture and handles exceptions. Local scripts can advance known ordinary tasks within a signed scope without a daemon, another planning session or model polling.

| Situation | Lead | Local behavior |
| --- | --- | --- |
| Question | Answer directly | No dispatch |
| Deterministic edit | Confirm replacement and tests | Apply localEdits only at a unique match |
| Independent task | Confirm model, paths, tests and budget | Legacy read-only workers claim and verify by dependency |
| Change, risk or missing input | Pause and review | Preserve versions and evidence without escalation |
| Migration, breaking change, native child or local tests | Use stepped review | Retain isolation and review |

## Plan

Prepare and sign old plans again. For trusted ordinary automated checks use trustedGate=true, retries=0 and delivery=inline. To apply only listed local patches and hold for review:

~~~json
{"drive":{"calls":0,"promote":false}}
~~~

calls must equal nonlocal task count. No automatic retries. The legacy model route required transport=readonly, round budget, projectBudget and per-task reserve. Trigger only signed work, never a planning model. Preserve human evaluation, integration and signature steps. Automatic merge requires integration=workspace, signed promote=true and no human gate. It never includes commit, push or release.

## Commands after flow.py --root PROJECT

1. prepare PLAN. Show digest, call count, merge choice, risk and evidence. Sign independently per [RC3](rc3.md).
2. authorize-drive HASH TERM SIGNATURE runs one bounded sequence by dependency, normally stopping after acceptance. A signature cannot replace explicit approval.
3. After approve or interruption use drive HASH TERM. Do not repeat accepted work. Check pending tickets and never resend without a reliable receipt. For exceptions inspect events.json or resume and revise the plan. Active calls cannot be forcibly recalled.
4. signal accepts a prior cursor. Check on opening, events or handoff. Use sync to rebuild views. Use capacity across projects without resetting totals. Only full windows qualify for release.

Local orchestration still incurs worker and lead context costs. Host startup costs remain. Apply formal release checks separately.
