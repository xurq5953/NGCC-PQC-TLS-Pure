# P04 native expansion gates

These gates verify the pinned PQMagic Aigis-Sig MODE2 adapter and the liboqs
ML-KEM-768 adapter through the B07 native protocol. Run them in the frozen
Ubuntu-24.04 WSL environment after the root native build barrier:

```sh
bash tests/native/expansion/run.sh --case P04-G01
bash tests/native/expansion/run.sh --case P04-G02
bash tests/native/expansion/run.sh --case P04-G03
bash tests/native/expansion/run.sh --case P04-G04
bash tests/native/expansion/run.sh --case P04-G05
bash tests/native/expansion/run.sh --case P04-G06
```

`--preflight-kem` runs only the existing normal and ASan/UBSan KEM adapter
binaries. `--preflight-registry` constructs the real `RegistryRunner`, checks
B07 secret-field handling, then transfers a ciphertext and private sidecar
read from a preceding `Execution` into real external decapsulation calls. It
checks a valid match, fixed-length bitflip and wrong-key implicit rejection,
missing/mismatched metadata, negative re-export binding, and the absence of
secret payload fields. Neither preflight builds binaries. Each gate
prints one JSON result with its actual assertion count, zero skipped checks,
failures, and a matching process exit code. `P04-G06` runs all six P03 gates,
so run it under the project's formal measurement lock.

All protocol gates use the P04 production composition registry, which keeps
valid declarations visible when an optional registered binary is absent.
`P04-G04` verifies this with an isolated build root containing the current
provenance and real ML-KEM binary while omitting Aigis; it does not move or
rewrite the frozen normal/ASan cache.

The launcher uses the frozen `.runtime/tools/uv` and `.runtime/tools/just`
executables and the P01-managed Python interpreter. It does not install
dependencies or compile native code. The standalone Aigis and KEM adapter
tests are executed from the P01 native and native-asan build roots, with their
binary hashes checked against `build-provenance.json`.
