# P07 command line

The CLI controls the authenticated P07 API at `http://127.0.0.1:20999/api/v1/business/pqc/v1`. It uses the existing FastSoy JWT and never accepts an actor ID, API URL, executable path, shell command, or arbitrary packet. `create`, `status`, `result`, and `cancel` work without the web UI. `run` invokes only `worker.pqc.engine --once`; `run --serve` runs that same serial queue continuously. The separate `worker-once` and `worker-serve` Just targets are convenient worker entry points.

Run these commands from the frozen Ubuntu-24.04 WSL repository using its bundled Just binary:

```sh
./.runtime/tools/just --justfile worker/pqc/Justfile init
./.runtime/tools/just --justfile worker/pqc/Justfile bank-start
```

`init` applies the reviewed P06 business migration through the existing private application initializer. Before the first P07 initialization, stop the P05-owned application using its existing `deploy/pqfin-tls/Justfile` target. P07 checks that owned process is stopped and stages the reviewed migration without resetting the database. It preserves the P01 framework and its existing initial migration. Start the API afterward with `bank-start`; the P05 TLS gateway remains managed through its existing P05 lifecycle.

The private runtime root is the `runtime_data_root` value in `.plan/repo_binding.local.json` and `.plan/environment.lock.json` (the paths must match). Set it for convenience from the frozen binding, then save an existing access JWT into that Linux filesystem root. Type or paste the JWT only at the hidden prompt; do not put it in shell history or a command argument:

```sh
P07_RUNTIME_ROOT="$(jq -er '.runtime_data_root' .plan/repo_binding.local.json)"
umask 077
IFS= read -r -s -p 'FastSoy access JWT: ' P07_JWT
printf '\n'
set -o noclobber
printf '%s' "$P07_JWT" > "$P07_RUNTIME_ROOT/cli.jwt"
set +o noclobber
unset P07_JWT
chmod 600 "$P07_RUNTIME_ROOT/cli.jwt"
```

Then inspect registered algorithms and TLS profiles:

```sh
./.runtime/tools/just --justfile worker/pqc/Justfile -- cli capabilities --token-file "$P07_RUNTIME_ROOT/cli.jwt"
```

The CLI verifies the frozen runtime binding, requires the token to live below that private Linux root, and opens it without following symlinks. The token file must be owned by the current Linux user, a regular file with one hard link, mode `0600`, and at most 8192 bytes. The root and any subdirectories in the token path must be owned mode `0700`. API responses are bounded, require HTTP 200 and the exact `code: "0000"` wrapper, and are normalized through the P02 control boundary before P02 Dataset, RunConfig, RunResult, capability, or TLS Profile validation.

Examples below use an existing token file. Every API command requires `--token-file`; the `run` worker command does not call the control API.

```sh
just_bin=("./.runtime/tools/just" --justfile worker/pqc/Justfile --)

# Optional synthetic-data helpers. The seed only generates business fixtures.
"${just_bin[@]}" cli dataset-generate --count 100 --seed 20261003 --token-file "$P07_RUNTIME_ROOT/cli.jwt"
DATASET_ID='replace-with-frozen-dataset-uuid'
"${just_bin[@]}" cli dataset-freeze "$DATASET_ID" --token-file "$P07_RUNTIME_ROOT/cli.jwt"

# Choose the exact registered signature triple shown by `capabilities`.
ALGORITHM_ID='replace-with-registered-algorithm-id'
PARAMETER_SET_ID='replace-with-registered-parameter-set-id'
IMPLEMENTATION_ID='replace-with-registered-implementation-id'
"${just_bin[@]}" cli create \
  --dataset-id "$DATASET_ID" \
  --algorithm-id "$ALGORITHM_ID" \
  --parameter-set-id "$PARAMETER_SET_ID" \
  --implementation-id "$IMPLEMENTATION_ID" \
  --tls-profile-id tls-hybrid-v1 \
  --packet-size 100 \
  --token-file "$P07_RUNTIME_ROOT/cli.jwt"

# A fixed amount-change demonstration can be requested only when the server was
# initialized explicitly with `init --demo-mode`; the server enforces this too.
"${just_bin[@]}" cli create --dataset-id "$DATASET_ID" \
  --algorithm-id "$ALGORITHM_ID" --parameter-set-id "$PARAMETER_SET_ID" \
  --implementation-id "$IMPLEMENTATION_ID" --tls-profile-id tls-hybrid-v1 \
  --fault-plan first-amount-plus-one --token-file "$P07_RUNTIME_ROOT/cli.jwt"

RUN_ID='replace-with-run-uuid-returned-by-create'
"${just_bin[@]}" cli run
"${just_bin[@]}" cli status "$RUN_ID" --token-file "$P07_RUNTIME_ROOT/cli.jwt"
"${just_bin[@]}" cli result "$RUN_ID" --token-file "$P07_RUNTIME_ROOT/cli.jwt"
"${just_bin[@]}" cli cancel "$RUN_ID" --token-file "$P07_RUNTIME_ROOT/cli.jwt"
```

To enable the demonstration fault plan, choose it at initialization time with `./.runtime/tools/just --justfile worker/pqc/Justfile -- init --demo-mode`. The `--` ends Just options before the recipe name. That policy is fixed for the private P07 runtime; initialization refuses to overwrite an existing different policy. The only supported fault changes the first signed payload amount by one fen after signing. It does not modify the frozen Dataset. No other payload edits are exposed.

Use `bank-status` to check the authenticated API process. `worker-once` handles the next queued Run; `worker-serve` keeps the serial worker alive. No CLI command uses a browser session, installs dependencies, or starts curl directly. The payment packets continue through the frozen P05 OQS curl and TLS gateway from the worker.

For the P07-G05 acceptance case, the root integrator explicitly stops its owned bank and uses `just --justfile tests/runs/Justfile fault-bank-start`. This selects one fixed test ASGI wrapper around the same P07 application. A private marker for the exact test Run delays only an already-committed real bank response beyond the unchanged 120-second curl deadline. Other requests use the same application normally. The helper refuses a running bank, an unstaged migration, occupied port, or an unowned process; it does not migrate or stop a service. After acceptance, stop the owned test service with `bank-stop`, then use `fault-bank-restore` to start the production P07 entrypoint. These service actions require the same approval as the initial bank switch.

## Experiment control extension 1.1.0

The ordinary UI creates managed FROZEN batches with automatic business seeds, then submits a persistent B×S×K×F Group once. The explicit-seed CLI above remains a compatibility interface. The existing SingleWorkerLease serializes all execution. Group submission creates only PLANNED Cases with reserved Run UUIDs; each tick materializes one Run and its Acceptance rows, restores and verifies public inputs, and permits execution only at READY. `worker-once` also handles a PLANNED-only queue.

Database snapshots own config.json and experiment.json. Atomic no-replace projection can restore missing public inputs; conflicts are preserved and block the group. Keys, signatures and uncertain payments are never regenerated or resent during recovery. Group cancellation is transactional with Run cancellation events. Unstarted children close from database state without prepare/native/TLS, keep null timings, and expose only confirmed result artifacts. Normal stop cancels PLANNED-only groups too. Terminal history continues to read logically deleted datasets.

Migration 0003_experiment_settings is additive and must be reviewed and explicitly applied to the target before service startup. The generated SQL and isolated forward-upgrade evidence are under .plan/changes and .plan/evidence. Use `just --justfile tests/experiments/Justfile all` for this increment's actual gates; a missing real dependency must remain BLOCKED.
