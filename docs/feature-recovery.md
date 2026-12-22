# Bounded local-worker restart

Explicit local opt-in:

    python -B -m roadmap.feature_execute --backend local-subprocess -- SOURCE PLAN STATE --patches PATCHES --python PYTHON --acceptance ACCEPTANCE --admitted ADMITTED --retry-replay-safe JOB

The declaration is per named acceptance or legacy test job, not a blanket policy.
Use it only when the trusted tests run without external effects and can be repeated
in a new disposable attempt. It binds to that job's persisted fingerprint.
This is not a sandbox and does not make arbitrary test programs replayable.
Patch work always rejects this declaration. The default requires no change; it
does not retry claims that have entered a worker.

When a claimed job's lease expires, its lock must be available and the previous
worker must not have published a receipt. The coordinator then durably records the
retired attempt and may reserve exactly one new independent ticket. A restart
between those transactions is supported. If the previous claim could still be
live, if a second attempt also fails, or if a job has not been declared safe,
the coordinator stops that job. A late old receipt is audited but cannot advance
a dependency. Non-idempotent external delivery and host-native model work are not
covered, and this does not prove an orphan descendant stopped.

Offline Linux probe (source is the CPC project checkout; DESTINATION is a new
temporary directory; only use in a process environment you control):

    mkdir "/tmp/cpc-recovery-sample-$$"
    python -B docs/feature-recovery-probe.py "$PWD" "/tmp/cpc-recovery-sample-$$"

It uses disposable local Git files, real OS workers and SIGKILL targeting only
their independently verified markers. It covers preserved unrelated work, a
synthetic delayed reply with the exact retired identity, a separate real late
reply after a live lock timed out, exactly one replacement, unchanged default
behavior, denied patch opt-in and both native/relay stub states. No target
project outside these toy checkouts is executed; no model or network is used.
