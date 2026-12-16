## RC60: local integration prototype

Requires a disposable dedicated Git checkout and Linux (POSIX advisory lock).
A transaction has one or two already-created direct children of the same
base commit; their declared writable file sets cannot overlap (casefolded,
including directory/file overlap). Only a managed `refs/rc60/<name>` ref
may move. The independent gate is a **trusted argv supplied by the operator**;
there is no automatic activation or execution of repository-provided commands.
Neither ordinary branch refs nor the working index of the input checkout are
modified. A candidate lives in a generated detached worktree, not the user
worktree.

```sh
python -m roadmap.rc60 --dedicated-repo deliver /dedicated/repo /outside/state plan.json
python -m roadmap.rc60 --dedicated-repo recover /dedicated/repo /outside/state
```

The plan dictionary contains `ref`, `base` (full object ID), `lanes` (a list
of `{"commit": "<full object ID>", "writes": ["exact/relative/file"]}`), and
`accept` (trusted argv). Use a new state directory for a distinct transaction.
Candidates are cherry-picked and tested. Conflicting or failed integration
does not publish code and returns unresolved paths if Git reports them.
The approved intent is persisted before compare-and-swap, including the
expected ref, candidate and checkout. Recovery recognizes an already published
candidate and never rewinds observed drift.

Not supported: generalized semantic/automatic conflict resolution, merges
from arbitrary histories, Windows, remote publishing, external writers
sharing a checkout or administrative mutation of the journal. Abrupt process
kill can leave the generated detached worktree for inspection/manual removal;
the managed ref can be recovered independently as long as the candidate Git
object remains available. Never prune objects while a transaction is pending.
