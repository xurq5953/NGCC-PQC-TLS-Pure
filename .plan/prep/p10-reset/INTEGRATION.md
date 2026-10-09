# P10 generated-demo reset (preparation only)

This draft is a stage-two cleanup command for the two closed demo profiles in
`.plan/prep/p10-config/config.py`. It is not an installed command and has not
been executed. Copy `reset.py` beside the reviewed P10 `config.py` as
`deploy/phase1/reset.py`; invoke it only through the lifecycle manager while
that manager still owns the deployment-wide lock and
`gateway.RUNTIME/p10-active-profile.json` marker. The marker, TLS gateway,
application databases, Redis, source tree, framework, native build, actor
account, and user evidence are outside this reset's deletion set.

## Required two-stage lifecycle

1. Resolve only `PQFIN_DEMO_PROFILE=main` or `clean` through the P10 profile
   adapter. Do not accept a database, path, username, or Run ID from the reset
   CLI. Authenticate as that profile's private `actor.json` account through
   the existing login flow; do not synthesize a token or read the password
   into logs.
2. Before stopping either service, have the lifecycle manager enumerate that
   actor's nonterminal Runs using the profile-bound ORM. For each
   such Run, call the real authenticated control endpoint
   `POST /api/v1/business/pqc/v1/runs/{run_id}/cancel`. Poll the real
   authenticated `GET /api/v1/business/pqc/v1/runs/{run_id}` endpoint until the original continuous worker has
   persisted one of `COMPLETED`, `COMPLETED_WITH_REJECTIONS`, `FAILED`,
   `CANCELLED`, or `RECOVERY_REQUIRED`. A cancel response alone is not proof
   of terminal closure. Any timeout, lost API, unknown Run state, or unresolved
   Attempt blocks the reset; do not force-delete the active Run.
3. Stop and reap the exact owned API and worker through the existing P10
   lifecycle manager. Keep its deployment-wide lock and profile marker. The
   reset repeats the API identity check, rejects leftover API/recovery files,
   takes the existing `worker.lock` with nonblocking `flock`, and refuses any
   `active-worker.json`. If any check fails, the manager must leave the marker
   and lock intact and report a blocked cleanup. It must not invoke recovery,
   signal a process, or remove a lease/workspace as part of reset.
4. With the original app/model registry configured against the fixed profile,
   run `"$FRAMEWORK/venv/bin/python" -B -m deploy.phase1.reset --yes-test-data`
   using the same pinned WSL framework interpreter and environment as the
   original worker. `$FRAMEWORK` is derived only from the fixed P10
   `framework_root`; it is not caller input. The only accepted CLI argument
   is `--yes-test-data`; `argparse` rejects alternate roots, database URLs,
   profiles, and paths. The manager retains
   the lock/marker until this command exits successfully, then performs its
   normal identity-checked shutdown/marker cleanup.

The actual API route prefix is the mounted control prefix shown above. Run
selection and owner checks remain server/ORM operations; the route's current
authenticated `User` is what authorizes cancellation. The reset command itself
does not send HTTP, start the API, start/restart the worker, or change the
database URL.

## Exact deletion boundary

The code rebinds the existing P07 runtime object through P10 `configure()`;
it does not load a caller-provided `DB_URL`. It imports the real P10 app and
uses its Tortoise registry plus `get_db_conn(Dataset)` and one
`in_transaction(...)`. Actor ownership comes only from the selected private
`actor.json` username resolved to the persisted enabled user ID. The actor
must still have exactly `R_PQC_OPERATOR`.

Dataset selection requires both that actor ID and the exact production
`GENERATOR_VERSION` imported from `app.business.pqc.domain.service`. Each
selected Dataset must have the fixed generated item shape and a valid
`DRAFT` or `FROZEN` state; a frozen Dataset must still match its canonical
bytes and digest. A candidate Dataset referenced by any other owner's Run
blocks the transaction. Every candidate Run must have the same owner, the
selected generated Dataset, a persisted matching terminal `RunResult`, only
closed Attempts, and no pending Acceptance rows. `SENT` Attempts and
nonterminal Runs block; cancellation and waiting must have completed before
the services stop.

Within the transaction, deletion follows the required FK `RESTRICT` order:

1. `RunEventRecord`
2. `AttemptRecord`
3. `Acceptance`
4. `RunContextRecord`
5. actor-owned `RunMetadata`
6. selected Dataset `PaymentItem`
7. actor-owned generated `Dataset`

No user/role/menu/API seed rows, cache entries, non-generated Dataset, other
owner's Run, database file, migration, source file, native directory, TLS
material, or evidence outside a deleted Run's own private directory is
changed. The code issues no raw SQL, `TRUNCATE`, downgrade, `unlink` of a
database, or broad directory removal.

After the transaction commits, it considers only the Run UUIDs that were
selected and deleted in that same process. A directory is removed only when
its name is the canonical lowercase UUID for that deleted owned Run and it is
a direct child of the selected profile's fixed `runs-p10-main` or
`runs-p10-clean` directory. It traverses with directory file descriptors,
rejects symlinks, mounted subtrees, cross-device entries, special files,
foreign ownership, incorrect private modes, and hard links, then removes only
that Run directory. It never scans for or deletes unreferenced UUID
directories. If a process is interrupted after the database commit but before
private directory removal, the orphan directory is preserved for manual
review; a later invocation cannot infer its owner from its name alone.

## Static-review limits

This is an implementation draft only. No reset, API cancellation, service
shutdown, database operation, test, or build was run while preparing it.
Before installation, review the imports against the final `deploy.phase1`
package and add isolated tests for CLI argument rejection, fixed-profile
binding, actor-owner selection, generated Dataset validation, FK order,
terminal/Attempt blockers, flock/active-worker refusal, and symlink/mount/
hard-link filesystem refusal. Formal P10 acceptance must separately exercise
the two profiles and manager-held lock/marker lifecycle. A static parse does
not establish any of those runtime properties.
