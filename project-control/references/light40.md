# Prefer the current session

Run `flow.py light plan.json` locally without model calls. Provide the goal, scope and minimum checks. Omit chat transcripts, tokens and secrets. The session can inspect related code, choose an approach, use tools, verify and repair within host permissions and project rules. Never skip tests to reduce usage.

    {"goal":"Fix price formatting","risk":"Ordinary","tasks":{"price":{"module":"orders","writes":["amount.mjs"],"tests":["node --test amount.test.mjs"]}}}

- **current** applies to ordinary unmanaged single-module work without migration, breaking changes or delegation. Show the plan, obtain confirmation, set confirmed=true and run native-open plan.json. Avoid redundant leads. Finish with native-close end.json, for example `{"id":"OPEN_RECEIPT_ID","result":"tested","evidence":["checks/test.log"],"note":"Amount and boundaries passed"}`. Close as blocked or cancelled before changing scope. native-recent returns the last five events. Never commit .workflow/native40.sqlite. Declared fingerprints and self-reported results cannot establish full diffs, signatures, formal usage or release evidence.
- **managed** follows [Current session](current.md) for signatures, approvals, role separation and acceptance. Resume and focus on demand. For a small low-risk card, assign only necessary workers. Specify intent, restrictions, interfaces and checks without dictating implementation. Use role=visual and model=auto where appropriate. Review desktop and mobile screenshots, hierarchy and key interactions. Revisit the plan before expanding business scope.
- Clarify unknown risks or missing boundaries. Light routing grants no permissions and changes no signatures. Account for formal trials separately, including the current session.
