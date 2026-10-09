# P03 independent integration review

Review scope: `native/core`, `native/baseline`, `contracts/v1`, `tools/contracts`,
and `.plan/environment.lock.json`, compared with the P03 plan and contract 1.0.0.
This file records independent review findings; it does not change production code.

## Findings for the integration owner

1. **RNG exit bypassed batch-output rollback.** In the reviewed revision,
   `native/core/main.c`'s RNG failure handler wrote `result.json` and immediately
   exited through `pq_rng_failure()`. That bypassed `execute()`'s `done:` rollback,
   so a later item failing after an earlier signature had been published could
   leave partial output files beside an error result. The owner reports that the
   handler now tracks this invocation's outputs and uses the same cleanup path;
   G06 exercises a second-call RNG failure in a real native process.
2. **FIFO reads could block before type validation.** `pq_read_file()` opened a
   reference without `O_NONBLOCK` and only then checked `S_ISREG`; opening a FIFO
   read-only can wait indefinitely. The owner reports adding nonblocking opens
   to the native reader and `Execution.read`; G04 includes a bounded FIFO case.
3. **Capability evidence did not match its frozen type.** `effective_capabilities`
   defines `implementation_evidence` as a `controlled_ref`, but the first
   launcher revision placed explanatory prose there. NativeRunner's startup
   selftest therefore failed P02 schema validation. The owner reports replacing
   it with a controlled proof reference backed by the real selftest record.
4. **Execution workspace cleanup was absent in the first reviewed revision.**
   The current launcher adds `Execution.cleanup()` plus context-manager methods;
   `NativeRunner.execute()` removes the workspace on exceptions, and startup
   selftests use `ExitStack` to clean every successful operation. The cleanup
   helper verifies the owned private-root path and directory mode before
   removal. `native/core/README.md` now demonstrates the context-manager API
   and describes exception/selftest cleanup. I found no remaining workspace-
   retention behavior in these paths.

These findings were sent to the integration owner before this test-only work.
This review does not reclassify or certify the owner's fixes; the executable
gates below must exercise the rebuilt artifacts.

## Acceptance coverage prepared

`gates.py` implements real launcher/native operations for G01-G05 and a
test-only RNG interposer plus sanitized-native run for G06. `run.sh` requires
prebuilt binaries and the frozen Python environment; it performs no configure,
compile, download, install, or benchmark. Each run reports assertion counts and
zero skips. The formal gate registration and evidence remain with the P03 owner.

## Current execution status and limits

- The latest build includes the precise `LIMIT_EXCEEDED` classification for
  oversized payload, private-key, and signature references. G04 asserts the
  exact error atom for all three; the root Agent is rerunning all six gates on
  this build before official evidence is recorded.
- G05 passed against the latest prebuilt binaries while the root Agent held the
  measurement lock: 14 assertions, zero skips. It exercises seven measured
  iterations after three warmups for each algorithm. Future benchmark runs must
  also remain inside the measurement lock.
- G01-G04 and G06 passed in earlier prebuild runs (10, 8, 7, 60, and 21,065
  assertions respectively), but those are not treated as final evidence after
  the owner's last source rebuild; the owner is rerunning them.
- Parser-invalid task JSON is rejected before a schema-valid result can be
  formed. Those cases assert exit 2 and no result; valid-task native operation
  errors assert the exact result atom, exit code, and event sequence.
