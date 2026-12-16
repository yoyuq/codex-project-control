# RC48 multi-round maintenance

Use Python 3.12 and Git in a trusted, clean checkout. Keep state outside the repository. No Codex CLI or background inference service is required. Tests inherit the current account. Use managed review for migrations, breaking changes and controlled projects.

## Plan

Prepare plan.json and a trusted accept.py in a dedicated directory. The [RC54 example](plan54.example.json) shows the shared round schema. Replace root, commit, lead, invariants and rounds. Each work key identifies a lane. Register paths and uses in modules. Python imports supplement explicit edges only for registered files. Declare dynamic, configuration and runtime dependencies. covers must include changed and downstream modules. The reviewer checks actual coverage, not just declarations. accept.py receives root and one-based round, exiting 0 on success. Set confirmed only after approval.

Keep writes disjoint. Use replaces to reference the last effective round of a decision. Record issues by key, state (open or fixed) and note. Reuse keys when reopening. Unplanned scope needs new approval. Keep snapshots and explicitly import current rules into new plans.

## Work and handoff

~~~powershell
$e='project-control/scripts/long48.py'
$d='D:/state/project1'
python -B $e $d start
python -B $e $d claim left worker1 1
python -B $e $d claim right worker2 1
# Run these in separate worker terminals. Supply the actual tickets.
python -B $e $d advance left TICKET1 "Added current marker"
python -B $e $d advance right TICKET2 "Added alias"
python -B $e $d notifications 0
python -B $e $d render
python -B $e $d brief
# Only at an idle boundary
python -B $e $d handoff 1 next
# After the last round
python -B $e $d verify
~~~

The host creates each independent session and passes its card and necessary rules. The first advance waits for peers. The last triggers joint acceptance. Proceed only on pass. On retry retain edits and issue new tickets to every lane. Stop on blocked. A timeout does not establish failure. Check render before recovery. The default wait is 420 seconds, adjustable to 900 via the final argument. Stop old processes and inspect changes before recover TERM confirmed-stopped. Reclaim under the new term. Review unexpected drift, proof errors or exhausted attempts manually.

notifications CURSOR returns relevant events and a new cursor. The caller handles exceptions and timeouts. There is no automatic chat notification. progress.html and progress.md are snapshots. brief writes brief.json with optional verified RC35-local inference and explicit decisions. Fall back to rules when unavailable.

The hash chain cannot prevent wholesale replacement. Shared directories check declared writes and changes after submission without authenticating the writer. Only regular file creation and modification are supported. Ignored and external paths are outside scope. Control test side effects separately. The engine never commits. Archive project and state by version.

Run `python -B checks48.py` at the root. The historical suite needs the RC40 fixtures. See [RC42](GUIDE-RC42.md) for the single-writer path. Do not mix engines on one project.
