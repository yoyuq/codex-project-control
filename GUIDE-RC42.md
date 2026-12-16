# RC42 single-writer guide

Use Python 3.12 and Git with a clean, independent, trusted checkout. Keep the state directory outside the project. Use managed review for migrations, breaking changes and controlled projects. One active writer per copy. No Codex CLI, background service or network is required.

## Prepare

1. Align outcomes, bounds, root, constraints and dependencies. Copy [the example](plan.example.json) to plan.json in the state directory. Replace the root and commit with the absolute path and git rev-parse HEAD. Adapt tasks, modules and checks. Use deps for mandatory order and priority for preferences. Before approval, `python -B precedence42.py draft.json plan.json "view>admin"` creates an unconfirmed draft where admin waits for view.
2. Supply a reviewed accept.py next to the plan. It receives the absolute project root and task ID. Exit 0 for success and nonzero for failure. Write diagnostics to standard output or error. Never execute worker-supplied commands. checks describes intent. The script must actually test it. Tests inherit your account permissions. Set confirmed=true after reviewing the full plan.
3. From the distribution root, replace sample paths and IDs. Run start only once.

~~~powershell
$e = 'project-control/scripts/engine42.py'
$d = 'D:/work/project-state'
python -B $e $d start
python -B $e $d claim owner1
python -B $e $d complete TICKET "Finished module and regression tests"
python -B $e $d status
# Claim subsequent tasks as needed. Check the current term before handoff.
python -B $e $d handoff 1 owner2
python -B $e $d brief
# After all work is accepted
python -B $e $d verify
python -B overview42.py $d dashboard.html
~~~

The host creates independent native sessions and sends only cards, paths, necessary background and constraints. Workers inspect source as needed. An adapter can claim after acceptance. complete checks scope and runs tests. Inspect failure evidence before repairing under the same ticket. Confirm previous processes have stopped before recover OLD_TICKET. Stop for drift, unexpected writes or scope changes. Reapprove new work from a clean baseline.

## Records

progress.md and progress.html update automatically. brief writes brief.json. overview42.py creates a searchable snapshot with optional usage.json. Use a different state directory for each project. SQLite and hashes detect drift without providing access control, signatures or monitoring outside the project. Archive the Git version, plan, receipts and state independently.

The example uses rules. Enable localModel only with verified RC35-local files matching local35.json. Local ranking and note classification fall back to rules. Binaries and historical test fixtures are excluded. See [Engine reference](project-control/references/engine42.md).
