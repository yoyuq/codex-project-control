# RC54 local coordinator

Use Python 3.12, Git, a local file system supporting hard links and a clean, independent Git checkout. The coordinator runs approved programs under your account. Review all test scripts. No model CLI, administrator privileges, sandbox or model service is required by the coordinator. It installs no global hooks. Local inference is optional and disabled in the example. See [Local models](project-control/references/local35.md) for the separate RC35-local directory.

## Plan one approved sequence

Use [plan54.example.json](plan54.example.json) as a structural example. Create a dedicated state directory outside the repository. Supply plan.json and a trusted accept.py. Set an absolute root, exact commit, initial lead, invariants and ordered rounds. accept.py receives the project directory and one-based round and must exit 0 only on success. Verify test coverage, paths and the full plan before setting confirmed=true. Use signed managed review for high-risk, migration, compatibility-breaking and controlled projects. Never edit an active plan or acceptance program.

Register paths and uses in modules. Static Python imports supplement declared edges. Each work key assigns a lane. Use at most two concurrent lanes with disjoint writes. Separate ordered dependencies into different rounds. The coordinator checks case collisions, scope and drift after submission. covers lists regression scope. The test script must enforce it.

Each focus item has a file, unique anchor and optional before and after line counts. Excerpts help locate code without proving semantics or restricting access. Record decisions with key, rule, modules and why. Use replaces to identify the previous effective round. Record defects with key, state and note. Reuse the key to reopen fixed issues.

## Start the driver

~~~powershell
$e='project-control/scripts/flow54.py'
$d='D:/state/demo'
python -B $e $d start
python -B $e $d route
python -B $e $d drive
~~~

Run start once. The driver runs in its own local process through a handoff boundary. The route determines single or parallel work. Lane changes, high complexity, explicit handoff or maxBlock end a block. The host creates the native sessions. Give each worker the state path, project path, assigned lane, term and constraints. Keep one session per lane until handoff. Do not copy unrelated conversations.

Run each lane in its own terminal with the same variables. The example is for left. Use right simultaneously for the second lane.

~~~powershell
python -B $e $d exchange 1 left
# After successful edits, replace TICKET with the actual value.
python -B $e $d exchange 1 left TICKET "Implemented optional page navigation"
~~~

The first exchange gets a card. Later exchanges submit a receipt and wait for the next card. Combine editing and submission in one tool call only when submission depends on a successful write. Keep the process open while the other lane finishes and checks run. Avoid repeated model polling. The next card arrives only after acceptance. On repair both lanes must confirm again. The driver restores relevant context and a failure excerpt.

Stop on handoff, closed or stop. On interruption or timeout, run render and check existing receipts. Never send a duplicate. The default driver wait is 900 seconds and the exchange wait is 420 seconds. If eligible, stop all old processes before running recover OLD_TERM confirmed-stopped. Reopen lanes with the new term. Escalate scope drift, invalid evidence or exhausted retries.

## Transfer and close

~~~powershell
python -B $e $d brief
python -B $e $d handoff 1 newLead
python -B $e $d route
python -B $e $d drive
# After all rounds
python -B $e $d verify
~~~

Start a new driver and new worker sessions after handoff. Never start two drivers on one state directory. progress.html and progress.md show the latest rendered state. architecture.json contains maintainers, decisions, versions and evidence. events.db holds the event chain. Hashes detect accidental drift but cannot prevent full replacement. Optional brief.json classifications are advisory. Verify actual session ownership via the host. Model selection is separate from task routing and session reuse.

The coordinator cannot provide operating system isolation, prevent external writes or start model sessions. Archive long-running projects separately. Review and transfer active rules across plans. Do not mix RC42, RC48 and RC54 entry points on one state.

## Verify locally

Run `python -B checks54.py` from the root. The full historical suite requires separate RC40 fixtures. Existing signed plans and state may bind script hashes, guide line numbers and localized enum values. Finish active work with its original build. Preserve the original records and start a reviewed plan in a separate copy when moving to this edition.
