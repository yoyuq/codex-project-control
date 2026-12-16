# RC55: one operator command per block

Use an approved, dedicated RC54 plan and state directory. From checkout root:

```sh
python -B -m roadmap.rc55 STATE start
# At a completed block boundary only, after electing the successor:
python -B -m roadmap.rc55 STATE handoff 1 successor
```

The command emits the route/epoch on stderr before awaiting receipts; stdout
receives one JSON result at the end. Use the existing RC54 worker exchange in
separate sessions. A new lead is never selected automatically. The stock service
still owns approval flags, tickets, writes, journal, test execution, and closure.
A client may continue from an already-started or already-transferred phase using
`resume`, or after first carrying out RC54 recovery explicitly.
It refuses pending leases or a lead-change boundary with no handoff.

For the two-block fixture, the legacy operator sequence was
`start → route → drive; handoff → route → drive`, six commands.
The RC55 counterpart needs two, 66.7% fewer operator commands. Optional `brief`
and separate `verify` are outside both counts; the stock driver also verifies on
closure. This is deterministic launch overhead, not a measurement of latency,
CPU, token savings, model overhead, or session setup time.

Linux defaults to a kernel filesystem watch on the state directory. The
coordinator processes existing receipts first, then waits for receipt creation
or an event-buffer overflow; the latter triggers a rescan. Its deadline remains
bounded. Unsupported platforms or watch-setup failure use the old 250 ms poll;
a lost watch falls back and immediately rescans. Pass `--wait poll` to choose
that reference behavior explicitly. Workers still use the stock exchange (its
own polling is unchanged). State directories must obey RC54's local-filesystem
requirements; a filesystem that silently loses all local notifications is not
supported by the watch backend and can use the poll option.

The result JSON includes `waiting`: backend, scheduled polling wakeups
(`idle_wakeups`), inotify read batches (`notifications`; includes unrelated
state activity), scans, and wait seconds. Kernel wait duration includes worker
think time and is not CPU time. An atomic-hard-link unit fixture checks that
the watch sees the same publication primitive as the stock worker.

Do not mix RC55 and legacy drivers against the same state. A lock left behind
by an interrupted process is fail-closed: verify the old process is gone before
removing only the wrapper's lock, and use the stock journal recovery procedure
if leases exist.
