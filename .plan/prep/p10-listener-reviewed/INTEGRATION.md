# P10 preserved-listener baseline correction

This is a review copy of `deploy/phase1/namespace.py`, not a production
change, test run, or acceptance result. The baseline snapshot must preserve
every complete owner identity observed for each fixed pre-existing listener.

P10 can observe several processes holding the same listening socket, such as
the project backend (two worker processes) and the original Nginx TLS
listeners. `_listener_identities()` already collects every PID owning every
listening inode and records each full identity. `_stable_baseline()` now
requires the two full snapshots to compare equal and at least one owner for
each preserved port; it does not collapse a list to one process or weaken
UID, PID/start-time, PGID, executable, cwd, or network-namespace checks.
Subsequent `_verify_baseline()` comparisons still require the complete owner
sets to be identical. Ports expected to be stopped in the isolated child
continue to require an empty owner list.

The only listener cardinality guard found in this module was
`_stable_baseline()`'s prior `len(...) == 1`. It was changed to `>= 1` here.
Other listener checks are exact empty/nonempty assertions for teardown and
remain unchanged.

## Required root integration

The matching one-line change in `deploy/phase1/gates.py:_listener_baseline`
is:

```diff
-    if first != second or any(len(first[str(port)]) != 1 for port in PRESERVED_PORTS):
+    if first != second or any(len(first[str(port)]) < 1 for port in PRESERVED_PORTS):
```

Keep the full list equality check. Do not stop, restart, or signal any
pre-existing listener to force a single PID. The namespace and G02 baselines
must keep validating every recorded identity before and after owned service
lifecycle actions.

No test, build, service, database, or network operation was performed for
this preparation change.
