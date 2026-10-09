# Registered native runner ABI 1

`pqfin-native --task <absolute private-workspace/task-UUID.json> --out <same-workspace>`.
The build fixes the allowed workspace root to the frozen WSL private data root's
`native` subdirectory. The Python launcher creates each task directory with mode
0700 and each flat controlled reference with mode 0600. No reference contains a
path. Existing outputs, symlinks, hard links, extra JSON keys, repeated JSON keys,
overlong values, wrong key metadata, and unsupported triples fail closed.

The common shell validates operation cardinalities before registry dispatch.
Adapters implement the sole `pqfin.h` ABI, own no paths, and return distinct
input/unavailable/internal status codes. On a processed verification, an invalid
signature is a data result (`valid=false`) with process exit 0. Allocation,
library, RNG, key import and file errors cannot be converted into that result.

Outputs are fsynced and atomically published without replacement. `result.json`
is published only after the complete operation. A failed operation has no partial
successful item result. Key files are bound to triple, format and SHA256 by private
metadata; public metadata also records the public key hash. Metadata is an
internal registration record, never a payment-provided key or an HTTP DTO.

Benchmark uses `PQFIN-BENCHMARK-V1`, three warmups and the explicit task iteration
count. Only adapter function calls are timed; allocation, key generation/import,
file IO and process startup remain outside compute counters. Wall time is separate.

Consume each execution through a context manager and copy only the outputs needed
by the controlled key store or the next operation before leaving the block:

```python
with runner.execute(triple, 'keygen', output_refs=['public', 'private']) as execution:
    public_key = execution.read('public')
    private_key = execution.read('private')
```

`Execution.cleanup()` removes that operation's private workspace. The launcher
also removes workspaces on exceptions, and initialization selftests clean all
temporary keys and signatures before publishing public capability proofs.
Callers that retain an execution outside a context manager must call cleanup
after consuming its outputs; long-lived keys belong in the controlled key store.
