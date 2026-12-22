# Bounded Python Git inventory

Run from the CPC package:

    python -m roadmap.cpc_run wide-scan --repo /path/to/committed/repo --commit FULL_HEAD_COMMIT --file-budget 1500

Git HEAD must be the exact full commit at the original repository root. Default
budgets: 1,000 eligible blobs, 16 MiB of eligible blob contents and 120 seconds.
Explicit caps: 2,500 blobs, 64 MiB, 300 seconds, 50,000 tree entries, 20 MiB raw
tree inventory. POSIX timer support is required. Individual Python blobs above
256 KiB and three supported packaging metadata files above 64 KiB are excluded.
If the admitted set is larger than the requested count or byte budget, the
command returns status `bounded_scope_not_admitted`, exit 2 and no partial graph.

Reads committed, locally present Git objects only. No source execution, plugin
imports, submodule traversal, working-tree reads, external frontend changes,
writes or dispatch. Nonregular and protected paths are counted without being
returned by inventory; known auxiliary top-level roots are excluded by the
listed policy. Unsupported formats and oversized items are included in the
exclusion counts, not silently added to the graph. Dynamic imports and actual
runtime behavior are not guaranteed. A graph is bounded static evidence; its
role labels are not assigned agents. All admitted files are resolved in one
graph, so relationships do not disappear at the previous 1,000-file boundary.

The prepared object path is a private same-process implementation interface.
No caller-supplied inventory JSON, path-to-object substitutions or additional
scope arguments are accepted. The legacy organizer CLI is unchanged.
