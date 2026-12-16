# RC26 managed project setup

Read [External checks](external.md) first. These instructions describe an older full distribution. Use [Current session](current.md) for current transport restrictions.

Run only in trusted independent local copies. Use Python 3.12, cryptography and Node. Historical live trials used a subscription login. init remains for compatibility. Keep project and controller code separate. Review native builds, repository tests and browser checks independently. Never provide workers with owner keys or control credentials.

## Offline rehearsal in the full kit

Run `python -B -X utf8 rehearse.py` and `python -B -X utf8 -m unittest discover` in the distribution. The rehearsal uses temporary projects, generated samples, temporary signatures and real Node tests without models or production projects. demo/index.html and example mission, plan, exam key and answers are format examples only. Independent reviewers freeze real questions in advance and withhold answers. A single-user host cannot guarantee secrecy. Use SHA-256 of sorted compact UTF-8 JSON without ASCII escaping.

## Initialize

The owner runs `python -I owner.py create EXTERNAL_PRIVATE_KEY_PATH` independently. Protect the passphrase and share only the public key. A separate controller credential or signed takeover is required across processes.

~~~powershell
$py=(Get-Command python -CommandType Application).Source
$env:FLOW_TOKEN = & $py -c "import secrets;print(secrets.token_hex(32))"
$root=(Resolve-Path ./pilot).Path
$sid=Read-Host 'New lead session UUID'
$model=Read-Host 'Actual model'
$pub=Read-Host 'Owner public key'
./control.ps1 --root $root launch Orders $sid $model $pub ./example-mission.json
./control.ps1 --root $root meter-full 1
./control.ps1 --root $root objective
./control.ps1 --root $root next
~~~

The sponsor freezes goals, hard rules, final checks and the exam fingerprint. Dedicated meter-full includes the first project request and work before opening. Daily meter-open deltas do not qualify. No verified usage means no cost conclusion. Use one continuous window per lead. Independently run exam KEY ANSWERS after each term or version change. Include Critical, Ordinary, Unknown and Invalidated items. Pause before changing goals or question sets. Use redirect-request CHARTER then redirect CHARTER SIGNATURE. Old approvals never expand permissions.

## Plan and deliver

Prefix commands with `./control.ps1 --root $root`.

1. Use brief, delta CURSOR and next for suggestions. impact PATHS and inspect show known downstream work, hints, skips and unregistered files. Manually check dynamic bindings and services.
2. Run critique, check and plan on the plan file. Preserve missionId, direction, hard rules, targets and decision. Assign roles and order producers first. Explain omitted dependents per path in impactReview and scan gaps in manualScope. Compare new requirements with the original objective and recheck earlier results.
3. UI plans require human=true and design reference, hierarchy, details and states. Set role=visual and separate=true. For logic-only edits supply unchangedUI. Never batch visual and logic tasks. Inspect actual references and retain independent review.
4. Narrow changes can use outputMode=patch. excerpts maps paths to full-file sha256 and one-based inclusive lines such as [[5,11],[17,21]]. Require unique, disjoint spans. Only edit shown ranges. Disable if full context is necessary. Test entire files.
5. Generate request approve. The owner checks the plan and signs independently via python -I owner.py sign KEY REQUEST. Use approve HASH SIGNATURE, then wave HASH TERM, inspect results and run gate HASH TERM. Historical domain: project-control/2.0-rc26. Temporary credentials never replace user approval.
6. Store 390.png, 1440.png and review JSON together in an independent directory. Use the canonical digest of candidate from request experience.

~~~json
{"candidate":"HASH","visual":"pending","controls":"pending","ref":"FEEDBACK_ID","notes":"Differences from reference"}
~~~

Run review FILE. Both verdicts support pending, accepted or rejected. Reject immediately pauses work. After both pass, regenerate request experience. The owner compares images, candidate and feedback, signs and runs experience HASH SIGNATURE TERM. Headers, width and hashes cannot prove appearance or provenance. Recheck goals, downstream and evidence before integrate HASH TERM SIGNATURE. Use plan as the last argument only with signed workspace approval.

- Record counterexamples and a new approach on failure. Two consecutive failures block reuse. Link repairs via repairOf such as 1/T1 and defectEvidence. Keep new requirements separate. cost-links excludes combined, unknown, simulated or incomplete costs from single-task learning.
- observe KEY MODULE TEXT SOURCE needs two independent sources. Inspect learn and submit useSignals for approval. Revoke via pref KEY empty revoke. Import only approved profiles across projects.
- Follow [Operations](operations.md) for takeover and rollback. Close with meter-close TERM, switch identity and repeat meter-full and exam. Reconcile receipts externally after the final answer completes. Unknown intervals never count as zero.
- snapshot SOURCE reads a stable RC2 or RC3 project. Launch a verified fresh copy and inherit SOURCE HASH. Import file versions, event summaries and round indexes only. Leave credentials, active agents, authorizations, rollback operations and source evidence behind. Review contracts and boundaries before rebuilding.
- incident FILE accepts only short version, module, code, trace and source IDs. Keep logs in the original environment. Index changes without inferring causes. view generates local pages. release-check MATRIX exits 3 for blocked or 2 for invalid inputs or execution errors. It cannot publish.
