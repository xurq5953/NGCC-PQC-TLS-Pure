# P10 namespace lifecycle integration notes

`namespace.py` is a preparation-only adapter for the fixed P10 manager. It has
not been installed as `deploy.phase1.namespace`, run, or accepted as a P10
gate. Its report deliberately uses `OBSERVED` and `formal_p10_pass: false`;
the P10 runner must make and count its own nonzero assertions before writing
any gate evidence.

The fixed Python integration export is
`deploy.phase1.namespace.run_offline_demo() -> dict[str, Any]`. It returns the
sanitized parent/child observation on success and raises
`NamespacePreparationBlocked` on failure. It accepts no arguments and never
returns a gate PASS.

## Fixed execution path

The eventual G03 action should invoke only the fixed module entrypoint from the
bound repository and P07 virtual environment:

```text
/home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c/framework/venv/bin/python -B -m deploy.phase1.namespace
```

No caller-supplied host, path, profile, port, binary, or command is accepted.
The helper uses `/usr/bin/unshare --user --map-current-user --net` and keeps
UID 1000. Its environment preserves the bound `HOME`, `PATH`, `ROOT`, and
`PYTHONPATH`, removes proxy variables, and fixes the P10 child mode internally.
Inside the new namespace it brings up `lo`, requires no other link or default
route, requires a direct `1.1.1.1:443` connect to fail specifically with
`ENETUNREACH`, and completes a separate loopback TCP echo.

The host manager must already be running `main`. The parent verifies the
manager marker and `status` reply, then records the full `/proc` identity for
each listener on ports 16379, 19999, 19527, 18443, and 19443. It asks the
manager to run only `stop-demo`, waits for that exact manager to exit, and
checks every saved listener identity again. It never signals those processes.

The namespace child starts a fresh Redis server only on loopback port 16379,
using the locked Redis 7.2.16 executable and its `installed_tool_sha256`
entry in `.plan/environment.lock.json`. The current lock records digest
`3e8714d5e04a7ac020626a6fbe063e485e110ee637286fe7ce5278a7b1386248` and the
observed 7.2.16 build string. The P07 Redis URL is read in memory and checked
for the fixed local host, port, and database 14; its password is placed only
in an owned mode-0600 `redis.conf`, never in argv, environment, logs, or
reports. The file is unlinked after an authenticated Redis PING succeeds.
The Redis child has its own process group, and cleanup validates its complete
`/proc` identity before using the existing bounded `stop_group` helper.

After Redis is ready, the child calls `manager.start("clean")` and
`manager.request("demo")` without running `health-check` first. The real P10
demo requires its clean actor to have zero existing Run and Dataset rows,
drives the actual static UI and API, and reconciles the generated 100- and
1000-item data, three Runs, 2100 result rows, transport Attempts, result
counts, tampered item, and repeat-history reads with SQLite. A nonempty clean
business profile must be reset through the separately controlled P10 reset
action before this helper is invoked; this helper never resets or deletes
business data. The parent restores `main` only after the child proves the
clean manager and private Redis have exited and all preserved listener
identities still match. An uncertain child or failed cleanup retains the
private concurrency marker and withholds main restoration for manual review.

Once the clean manager has stopped, the child also tests missing offline
resources through the reviewed `deploy.phase1.assets._manifest_at` loader. It
creates a unique `.p10-assets-stage-<uuid>` with the locked expected inputs and
a manifest whose Iconify directory omits the required JSON collection. The
actual loader must reject it with the fixed collection-allowlist error. The
stage is removed only via `_cleanup_stage` using the captured device/inode;
published `p10-assets` is never touched. The report sets
`demo.missing_resource_refused: true` only after rejection and exact cleanup.

## Gate wiring

- **G03** must consume a fresh invocation's namespace inode, loopback-only
  route/link checks, exact external-connect errno, authenticated private Redis
  probe, real clean-profile manager/API/TLS ownership, complete offline demo,
  successful owned cleanup, unchanged parent listener identities, and
  restored main manager. The namespace preflight JSON is only prior capability
  evidence and cannot satisfy this gate.
- **G04** may re-read only the Run IDs and retained evidence created by that
  same G03 invocation. `demo.g04_projection` is the canonical browser/ORM
  projection, with its matching SHA-256 and `browser_attempt_id`. The offline
  adapter retains this exact projection in the mode-0600
  `g04-projection.json` under the private attempt directory, alongside the
  browser phase observations and five screenshots. The projection carries
  exactly two `public_technical_details` records, sourced from the visible
  dashboard DOM for the classical and hybrid history Runs. Their Run/packet/
  request bindings and per-record canonical DOM hashes are retained in both
  create and repeat-query browser observations; unknown public facts keep an
  explicit null/UNKNOWN representation. G04 must independently
  reopen those files, compare the canonical projection hash and each screenshot
  hash, and re-read the real configured classic/PQ identities, shared
  1000-item Dataset digest, distinct Run IDs and keys, exact actual
  Result/Acceptance/Attempt counts and fingerprints, tamper outcome, repeated
  history GETs, and unchanged persistence. G03's missing-resource refusal is a
  separate namespace `demo` assertion, not a fabricated browser observation.
- **G02** still needs its own manager start/health/stop/restart cycle and real
  C-sign/verify health cases for both TLS profiles. The namespace demo does
  not replace that gate.
- **G05** remains the isolated reset-boundary test. The namespace helper never
  calls `reset-demo` and never removes profile databases or Run artifacts.

The release manager's deployment lock and active-profile marker remain the
authority for every `main`/`clean` service lifecycle. The helper's mode-0600
namespace marker only prevents duplicate namespace demonstrations; it does
not replace, bypass, or edit the manager lock. P10 orchestration should hold
the usual release-role global lock for the full top-level case. The adapter
sets one absolute `CLOCK_MONOTONIC_RAW` deadline 3400 seconds from entry;
the formal caller must keep the whole case within its 3600-second upper
bound. The same internal deadline is passed to `manager.start` and
`manager.request` (the manager APIs must support their reviewed keyword-only
`deadline` parameter). The child wait is capped at
`min(3100 seconds, remaining deadline minus the 180-second cleanup/restore
reserve)`. The demo action is separately bounded inside the manager at 2500
seconds, its client at 2600 seconds, and the full offline browser demo at
2400 seconds. Main restoration and owned cleanup consume the remaining
deadline; any expired deadline, failed cleanup, or failed restoration is
BLOCKED and leaves ownership evidence for recovery. The adapter never starts
background cleanup or signals services by port or process name.

The full browser/database demo uses one absolute RAW deadline of 2400 seconds
for both browser phases, ORM reconciliation, projection writing, and cleanup,
with 120 seconds reserved for cleanup. Each browser phase is capped at
`min(1800 seconds, remaining demo budget)`; its Node driver receives a smaller
budget leaving 20 seconds for Chromium close and exact process-group cleanup.

## Preparation limits

The stored preflight observed a distinct network namespace, `lo` only, and
external errno 101 (`ENETUNREACH`) on the bound host. It is marked
`SUPPORTED` for namespace capability and `formal_P10: NOT_RUN`; it did not
start Redis, P10 services, a browser, or a payment Run. This source and note
are likewise static preparation only. The exact generated capability triple
and deterministic uint32 seeds are assembled in the owned acceptance adapter
from the authenticated `/capabilities` response; no browser result or TLS/C
execution has been performed by this preparation work.
