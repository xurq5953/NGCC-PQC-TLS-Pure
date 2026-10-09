# P10 manager lifecycle integration (preparation only)

This draft defines the persistent owner process for the fixed `main` and
`clean` profiles. It is not a runnable deployment: the module entry point is
still guarded by `PREPARATION_ONLY`, and no service, browser, database, or
acceptance action has been executed here.

## Fixed process and IPC boundary

`start(profile)` launches one `deploy.phase1.manager __serve --profile
<main|clean>` process from the repository root. That process holds
`gateway.RUNTIME/p10-control/deployment.lock` for its complete lifetime and
owns the exact profile marker at `gateway.RUNTIME/p10-active-profile.json`.
API, worker, UI, TLS and action children are started only through the fixed
profile configuration and the existing release lifecycle.

The private Unix socket accepts one bounded JSON line with exactly
`action` and `yes_test_data`. The accepted actions are `status`,
`health-check`, `prepare-stop`, `demo`, `reset-demo`, `stop-demo`,
`demo-audit`, `reset-sentinel-seed`, `reset-boundary-probes`, and
`reset-sentinel-audit`. `reset-demo` requires `yes_test_data: true`. The four
audit/sentinel actions require the `clean` profile.
Recovery mode only accepts `status`, `prepare-stop`, and `stop-demo`.

The four fixed audit/sentinel children run
`python -B -m deploy.phase1.acceptance_actions <action>` with no request body.
Their action-specific evidence input remains owned and validated by that
module. The manager accepts only the bounded non-PASS summary: `SAFE`, a
positive assertion count, `profile_id: clean`, `observations_only: true`,
`formal_p10_pass: false`, and `private_values_emitted: false`. `reset-demo`
runs the existing
`python -B -m deploy.phase1.acceptance reset-demo --yes-test-data`; it must
preserve the acceptance module's reset marker, lock, and TLS checks. Provision
continues to use `deploy.phase1.provision` as a separate explicit mode.

## Startup, shutdown, and recovery

SIGTERM and SIGINT handlers are installed before the marker, TLS, API, worker,
or UI is started. During startup, a signal raises the manager's controlled
shutdown exception so action/API child `finally` blocks can wait and reap.
After the service loop begins, a signal closes the loop and enters ordered
shutdown.

Before terminating application children, shutdown runs the actual P07
`prepare-stop` action whenever manager/lifecycle registrations or owner files
show application children. Only a proven `safe_to_stop` result permits the
ordered lifecycle stop and direct-child reaping. The final sweep includes
manager-tracked children and `life._PROCESSES`, so a lifecycle process that
was spawned before its owner file was written is still accounted for. If the
proof, stop, or reap fails, the manager keeps the deployment lock and recovery
records, reports `BLOCKED`, and accepts only inspection or a retry of the safe
stop. It does not label that state stopped or remove the marker.

On successful cleanup, marker removal requires byte-for-byte equality with
the manager's original marker. Socket removal requires the same socket
device, inode, owner, mode, and link count captured after bind. The manager
client waits for the marker to disappear and then waits for the actual manager
child to exit; its bounded wait does not kill the manager on timeout. A
startup caller that times out requests SIGTERM and similarly retains the
manager registration if safe rollback has not completed.

`reset-demo` first proves the Run boundary, pauses UI/worker/API, invokes the
acceptance reset action, and restores the serving lifecycle even after a
rejected reset. A partial pause attempts the same restoration; failed
restoration remains `BLOCKED` under the manager lock.

## Root integration and verification boundary

The root integrator must connect only the fixed release CLI adapters, review
the `acceptance_actions` function names/status envelope against its module,
and keep profile/application/Redis/TLS paths aligned with the reviewed
configuration. In particular, audit actions may return bounded observation
summaries; they do not establish a P10 formal pass. The parent deployment
driver remains responsible for calling provision explicitly, setting up the
fixed release assets, and running the formal lifecycle/browser gates.

No runtime behavior, signal timing, P07 stop proof, child reaping, or
acceptance-action interoperability is claimed verified by this draft.
