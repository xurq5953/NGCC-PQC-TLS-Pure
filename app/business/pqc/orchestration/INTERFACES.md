# P07 S01–S03 integration boundary

Main Agent owns service.py, repository.py, runtime_files.py, control.py, bank_routes.py,
worker/pqc/{engine,lease,runtime,entrypoint}.py and all shared native/TLS changes.

`service.create(actor,dataset_id,algorithm,tls_profile_id, *,packet_size=100,fault_plan=None)`
preflights the frozen signature registry and Dataset, allocates the Run UUID,
stores immutable P02 RunConfig plus separate fixed experiment metadata, and queues
the P06 Run. `prepare(run_id, *,cancellation_check=None,process_observer=None)`
returns context, records, payloads, manifest and capability from one actual keygen;
private key bytes are only in owned0700/0600 secrets. No control input supplies
an executable, path, endpoint, key or arbitrary payload.

Bank `/packets` requires the P05 sealed Gateway and both DB/file RunContext,
uses one P05 real verify_batch, then P06 sealed acceptance for each valid item.
Success is exact `packet_result`; `/verify-packet` retains verification-only semantics.
Gateway/native evidence is linked by the same Nginx request ID in separate journals,
not by adding unknown fields to P02 DTOs.

Internal repository.snapshot(run_id) returns actor/config/state/dataset/context/items/attempts.
Internal repository.event(kind, ...) creates an unsequenced B08 event for P06 append_event.
`claim_next(lease)` requires a held cross-process flock, CAS QUEUED→PREFLIGHT and
assigns an event atomically. `save_terminal(lease,run_id,result)` compares all items
and attempts with real DB observations and commits state/result/event atomically.
Only root writes these state functions. Terminal item results remain immutable.

Storage root is frozen `profiles.tls.gateway.RUNTIME / 'runs' / <canonical UUID>`.
runtime_files provides run_directory(create=False), read(path,max), write_once,
publish_json, json_bytes, policy(run_id), cancelled, request_cancel. JSON result,
config, context, experiment, keygen, sign and per-packet observation files contain
public facts; packets and secrets are excluded from artifact download allowlists.

Agent A exclusively owns orchestration/artifacts.py, observations.py, read_routes.py
and tests/runs/test_artifacts.py. It must validate existing P02 RunResult and never
write state, acceptance, attempts or events. Result assembly takes a real snapshot,
measured timings/curve/environment/build IDs/error and returns the exact schema.
Public artifact reads require actor owner authorization and a closed file allowlist.

Agent B exclusively owns worker/pqc/cli.py, Justfile, run.sh, README.md and
tests/runs/test_cli.py. CLI control requests use existing JWT via an owned0600 file
and fixed localhost20999 HTTP control endpoints; packets use frozen OQS curl only.
Worker invocation `python -B -m worker.pqc.engine --once` processes the next queued
Run; --serve runs the serial queue. No --actor-id or free URL/command.
