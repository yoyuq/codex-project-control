# RC3.1 independent integration checks

RC3 workers tried to run tests despite read-only instructions. Browser dependencies crossed unit boundaries, all calls used Astra, and a 390px viewport produced a 395px page. Initial frame timing failed before a successful retest. Keep both results.

## Preflight

Provide reconciled rows, estimated controllers and workers, and release limit. Role medians exclude extra reviews, exceptions and rework. Warnings never change budgets, permissions, quality criteria or models. critique flags plans where every task is deep. Separate creation from external verification.

## Services and interfaces

Keep independent unit checks per task. Move listening sockets, requests and combined UI/service checks into integrationTests without dropping original coverage. Keep scripts and configuration read-only and separate from writes and unit files. Use a trusted browser on a candidate copy with local services only. Do not broaden worker network access.

Set human=true for the example site.

~~~json
{"integrationTests":{"browser":{"files":["qa/browser.cjs","qa/accept.test.mjs"],"needs":["server.mjs","index.html","app.mjs","styles.css"],"criterion":"Reject on isolation, amount, retry or overflow failures at either width"}}}
~~~

Games require frames and viewport. Use current writes or merged files for needs. Keep suiteBaseline hashes. Reapprove changed tests. Use gate to create a candidate, take the canonical candidate digest from request experience and use the round plan hash. Bind via suite index.json.

~~~json
{"candidate":"CANDIDATE_HASH","plan":"PLAN_HASH","results":{"browser":{"file":"browser.json"}}}
~~~

Keep conclusions, raw evidence index and candidate ID. Example browser.json:

~~~json
{"name":"browser","plan":"PLAN_HASH","candidate":"CANDIDATE_HASH","suite":{"qa/browser.cjs":"HASH1","qa/accept.test.mjs":"HASH2"},"passed":true,"samples":[{"width":390,"scrollWidth":390,"errors":[]},{"width":1440,"scrollWidth":1440,"errors":[]}]}
~~~

Use the same dimensions for viewport. Record p95Frame and p95Input in milliseconds for at least three samples. Keep every result. Fail if any exceed 50 or 150 respectively. Hash checks cannot detect withheld samples or forged provenance. Review raw records and screenshots. Bind evidence to experience approval and recheck original tests and archived report hashes at merge. Recheck after rejection or change.

The original revision had no fresh real-world acceptance. Do not carry over old approvals, databases or scores. Local checks do not deploy or adapt arbitrary engines.
