# P10 exact generated-data reset (reviewed preparation copy)

This is an isolated preparation copy for eventual placement beside the reviewed
P10 profile adapter as `deploy/phase1/reset.py`. It has not been installed or
executed. No database, service, test, or build operation was run.

The fixed profile adapter supplies the only application DB, Run directory,
actor file, runtime root, and Redis profile. The CLI accepts only
`--yes-test-data`; callers cannot choose a path, DB URL, username, profile, or
Run ID. The private actor must remain the unique enabled `R_PQC_OPERATOR` with
the seeded `self` data scope. User/role/menu/API rows, credentials, evidence,
cache entries, other owners, non-generated datasets, and non-owned runtime
paths are outside the deletion set.

The manager must authenticate as that actor, cancel each of its nonterminal
Runs through the real control API, and poll until the persisted state is
explicitly terminal. It then stops and reaps the exact owned API and continuous
worker while retaining the deployment lock and active-profile marker. The
reset command independently requires the app/worker to be stopped, the worker
lease to be free and absent, and the selected Run directory to stay within its
fixed private boundary. It does not cancel, recover, start, stop, signal, or
clean up a worker. Any ambiguous state blocks.

Dataset selection is limited to the actor owner ID and the production
`GENERATOR_VERSION`. The code checks the fixed schema fields and count, then
obtains the expected full payload from the actual production domain `generate`
function for the persisted uint32 seed and item count. A narrow temporary
wrapper captures the domain validator's canonical payload and stops at the
generator's first `get_db_conn` request, before a DB connection or transaction
is opened; both patched module functions are restored in `finally`. Stored
rows must equal that complete deterministic payload. A FROZEN Dataset's
canonical bytes and digest are recalculated from the expected payload; an
altered but valid-looking row is refused. This avoids maintaining a second
copy of the PRNG routine and binds the check to the production
`FIXTURE_PAYER_ID`, `GENERATOR_VERSION`, and `_validate_generated_items` path.

Every Run attached to a selected Dataset must belong to the same actor, have a
canonical UUID, be terminal, retain an internally matching terminal result,
match the selected dataset ID/digest and generator version, have only closed
Attempts, and contain no pending Acceptance. Cross-owner references and any
actor-owned nonterminal Run block the transaction.

The transaction uses the ORM and `get_db_conn(Dataset)` in FK `RESTRICT`
order: `RunEventRecord`, `AttemptRecord`, `Acceptance`, `RunContextRecord`,
actor-owned `RunMetadata`, selected Dataset `PaymentItem`, then the generated
`Dataset`. Only after commit does the command remove a canonical UUID directory
whose matching owned Run was deleted in this same invocation. Directory-fd
traversal rejects symlinks, special files, hard links, mount/device escapes,
foreign ownership, and incorrect private modes. It never infers ownership of
an orphan directory on a later run.

No test, static parser, service, API cancellation, database operation, build,
browser, or network action was run for this copy. It is not P10 acceptance
evidence and makes no PASS claim.
