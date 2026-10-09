# P10 acceptance preparation

These files are preparation drafts only. They do not create a P10 gate record,
run a gate, or establish readiness. The official entry point remains
`tools/planctl.py verify P10 [--case P10-Gxx]`; its root-owned registration must
be added only after the P08/P09 dependency evidence and the final release
snapshot are reviewed. The current P09 evidence still has G04 and G07 failures,
so P10 execution must remain blocked until the owner refreshes and clears the
dependency status. No P10 command was run while preparing these files.

`acceptance.py` is intended to be installed as
`deploy/phase1/acceptance.py`, beside the reviewed `config.py`, `assets.py`,
`manager.py`, `lifecycle.py`, `provision.py`, `reset.py`, and offline demo
adapter. It exposes only the four manager-child actions
`health-check`, `prepare-stop`, `demo`, and `reset-demo`; paths, profiles,
hosts, ports, and shell commands are not caller-selectable. The child prints
sanitized bounded JSON and never returns the actor password, bearer token,
HTTP bodies, or private file contents. `SAFE` and `RESET` are child-action
statuses, not formal gate results. Formal PASS must come from the six-gate
runner with actual assertions greater than zero and zero skips.

The health action binds the configured fixed profile, verifies the registered
P07 API and both P05 TLS listener identities, logs in through the normal
`/api/v1/auth/login` endpoint, and uses the authenticated control API to create
and freeze a one-item Dataset. It selects ECDSA/classical and ML-DSA/hybrid
from the actual capabilities response, creates two real Runs, waits for
committed Results, and checks each one-item Acceptance, confirmed Attempt,
profile, digest, and terminal state. A private mode-0600 record makes the next
health invocation read back those same Results and digest after restart instead
of creating another Run. A crash left in an exact `PREPARING` record fails
closed with the fixed `HEALTH_CHECK_PREPARATION_PENDING_RESET_REQUIRED`
reason code; health-check never creates a second pair of Runs. Only an explicit
`reset-demo --yes-test-data` may retire that profile's exact recognized
`PREPARING` or `READY` marker, and only after the real ORM reset succeeds and
post-reset ORM queries confirm the selected actor's generated Dataset/Run IDs
are gone. The marker's project/profile/schema, bytes, inode identity, and any
READY Dataset/Run references are checked before retirement. Unknown marker
shapes and references outside the selected actor's generated data are preserved.
Control API responses pass through the shared strict `normalize_control`
wrapper/key adapter before health logic reads canonical snake_case DTOs. The
fixed internal health/stop read polling interval is 1.25 seconds to stay below
the release Guard request budget; the product UI poll interval is unchanged.
This is an actual end-to-end C/TLS design, not a port-open substitute, but it
has not been executed.

The `prepare-stop` child reads only the selected isolated profile's actor-owned
nonterminal Run IDs from its configured SQLite database. It then uses ordinary
authenticated API GET/POST requests to cancel each one and waits for all of
them to reach terminal state. It does not signal processes or modify Run rows.
The lifecycle manager may stop the exact registered worker/API only after the
returned `safe_to_stop` is true. The G02 scenario still needs to stage a real
active Run and assert that the cancellation count is positive; an idle stop may
legitimately return a safe boundary with zero cancellations.

The `demo` child delegates to the existing real-browser adapter, whose UI
requests use the P07 control routes and P07 worker. It checks the adapter's
actual persisted DB/Result/Attempt reconciliation and fixed three-Run outcome.
Its bounded `SAFE` summary forwards the adapter's already-checked
`all_real_run_counts_match_database`,
`distinct_run_keys_proven_by_public_context`, and
`historical_gets_left_result_acceptance_attempts_unchanged` observations; it
does not synthesize these values.
The adapter requires zero actor-owned Dataset/Run rows at entry. Therefore the
G02 health profile must be distinct from the profile used for the G03 full
demo, or the root sequence must safely reset that profile between gates. G04
should reconcile the exact G03 observations and persisted rows; it should not
rerun the 2,100-item payment matrix.

The `reset-demo` child requires its explicit `--yes-test-data` confirmation
and has deliberately stronger preconditions than a live service stop: API
owner absent, worker owner absent, P05 TLS gateway still live and owned, and
the existing manager marker unchanged. It snapshots only the selected actor's
generated Dataset/Run IDs, calls the dedicated ORM/path-safe reset helper,
re-queries that generated scope, and only then atomically retires an exact
profile-owned health marker. A failed/non-demo reset cannot retire the marker;
unknown or foreign marker evidence is preserved. It confirms the manager
marker and exact TLS gateway identity remain unchanged. The current manager's
`reset-demo` branch calls `_run_action` directly while API/worker may be
running, so it will be refused here. Root integration must add an explicit
manager-owned sequence that, under the still-held global deployment lock and
marker, drains through `prepare-stop`, stops only the owned UI/API/worker,
confirms their identities and lease are gone, runs this child reset while the
TLS gateway remains up, and restores the services if the manager is to remain
available. Do not use `stop-demo` for this sequence: that path stops TLS and
eventually removes the manager marker and lock.

## Six-gate execution contract

`.plan/prep/p10-acceptance/runtime.py` defines the fixed gate IDs, required
observations, an assertion counter, and a final report validator. It does not
implement or invoke gates. The root-owned gate bodies must provide these real
observations:

| Gate | Required measured work |
|---|---|
| G01 | Current route/evidence/source/lock/provenance check. Run the predecessor queue once in the final serial root workflow, not recursively once per P10 gate. |
| G02 | Exact owned start, real authenticated C/TLS Runs through both profiles, a deliberately active Run cancelled via ordinary login/API, exact stop/restart, and read-only verification that the original health Run history survived. Confirm the P01 services on 16379/19999/19527 were not stopped or signalled. |
| G03 | Full offline browser demo inside the isolated loopback-only network namespace; prove a different namespace inode, only `lo`, no default route, direct numeric external TCP/443 failure, loopback success, real browser/TLS/C/acceptance success, and an explicit missing-resource failure. No host firewall or proxy-based fake isolation. |
| G04 | Reconcile the exact G03 100-item tamper Run and two 1000-item classical/PQ Runs across UI, Dataset, RunConfig, RunContext, Acceptance, Attempt, Result, artifacts, details, history, and valid repeat-query behavior. Preserve same 1000-item digest and distinct Run IDs/keys. Do not execute a second 2100-item matrix. |
| G05 | Positive reset of owned generated data plus exact negative cases for empty/root/symlink/foreign DB/active API or worker/unregistered Run and retained source/cache/evidence/gateway/marker sentinels. Reset only through the dedicated reset helper after the actual API/worker stop. |
| G06 | Current offline package inventory and hashes, runtime/source provenance, license and implementation closure, bounded secret scan, and hardware/runtime support matrix. Do not claim offline rebuild or unmeasured CPU support. |

Each gate command must emit one final JSON report with its exact gate ID,
`status=PASS`, at least one assertion, `skipped=0`, no failures, and only
repository-relative artifacts. The existing planctl runner also binds command,
exit code, source snapshot, and output artifact. The new Justfile calls only
the fixed official planctl interface; it cannot pass until root registers the
P10 gate catalog and gate commands.

## Integration blockers and known missing interfaces

- P10 hard-depends on P08 and P09. Root must re-read current routes/evidence;
  the latest known P09 raw run had G04 and G07 failing, so there is no P10
  readiness claim here.
- `manager.py` is not an executable release entry point yet: its module guard
  ends in `PREPARATION_ONLY`, its normal manager start does not perform the
  separately required one-time provision, and its `reset-demo` dispatch does
  not establish the stopped API/worker precondition. Root must integrate and
  review those exact lifecycle transitions before removing the guard.
- `acceptance.py` imports sibling modules after installation under
  `deploy/phase1`. Their current copies live under `.plan/prep` and are not an
  installed Python package. Do not change imports to use `.plan` as a runtime
  package; root must install the reviewed copies into the release package.
- The namespace draft still imports lifecycle hooks that are not present in
  `lifecycle.py`, including namespace resource start/stop, exact parent service
  restoration, namespace orphan cleanup, and manager-global-lock ownership.
  The one-time `unshare` preflight is not a full demo. G03 must remain blocked
  until these concrete owner functions exist and the real namespace run proves
  teardown/restoration.
- `reset.reset()` returns lowercase `status="reset"`, and is designed to run
  only after the P07 application/worker stop checks pass. `acceptance.py`
  maps that observed result to the manager's existing `RESET` child status; it
  does not weaken the helper. The current manager child's 600-second timeout
  also bounds a full drain; root must confirm this is sufficient for the
  selected fixed demo profile or increase only the fixed action timeout. The
  prepared browser adapter allows up to 3900 seconds, while manager `_run_action`
  currently kills the demo child at 2400 seconds and its IPC client waits 2500;
  those bounds need one consistent fixed value before formal G03/G04.
- `.plan/gates/P10.json`, the actual six gate bodies, P10 package/docs/license
  inventory, and release lifecycle startup/restart gate registration are not
  created by this preparation task. Root owns those shared and evidence files.

No tests, builds, services, browser, network probes, or DB operations were run.
These drafts require root review, integration, formatting, and subsequent
serial formal execution before any result can be reported.
