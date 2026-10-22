# Official top-ten signature adapters

The first ten entries in the official Digital Signature category are locked in
`sources.json`. The corresponding attachment paths in the parent Round 1 page
are used because the category page contains stale attachment paths. Original ZIP
bytes are retained in `../../downloads/`; SHA-256 is checked before every build.
Existing source locks are never silently replaced after a hash mismatch.

| Official entry | Selected configuration | Result |
| --- | --- | --- |
| Aigis-Sig+ | Reference I SHA3 | Blocked: known official implementation defects; historical local-fix1 patches excluded |
| BiT | Reference BiT-128, `BIT_USE_SHAKE=1` | Build and 23 primitive adapter checks pass |
| CEDRUS+C | CEDRUSC-160f inspected | Blocked: only ICCS auxiliary hash path supplied |
| CEDRUSα | CEDRUSALPHA-160f inspected | Blocked: only ICCS auxiliary hash path supplied |
| Chinith | sm4th_d3_128f_loose and other supplied variants inspected | Blocked: ICCS random-oracle/hash path |
| COMPASS-SIG | Reference root directory, `COMPASS_SIG_MODE=128`, SHAKE | Build and 23 primitive adapter checks pass |
| CS | CS-128 inspected | Blocked: H/G use ICCS pseudoXOF and DRNG |
| DARTS | Official Additional DARTS_FIPS202 Reference DARTS128, `SIGN_MODE=128` | Build and 23 primitive adapter checks pass |
| DOVE | Nested reference RAR, classic and pkc_skc variants inspected | Blocked: ICCS pseudoXOF in core signature functions |
| Facto-DSA | Reference Facto-DSA-128 inspected | Blocked: ICCS sm3hash/pseudoXOF |

COMPASS's root Reference source has real FIPS 202 SHAKE; its similarly named
parameter subdirectories use ICCS replacements and are deliberately excluded.
DARTS's main Reference directory also uses ICCS; only its explicitly supplied
FIPS202 additional implementation is used. No hash scheme is invented or replaced.

| ABI ID | Public key | Secret key | Signature |
| --- | ---: | ---: | ---: |
| bit-128-shake | 1048 | 1864 | 1504 |
| compass-sig-128-shake | 1664 | 960 | 2080 |
| darts-128-shake | 1120 | 1536 | 1449 |

All sizes are bytes. These three signatures use fixed encoding sizes. The
COMPASS context-string API is called with an empty context; no extra prehash is
introduced. The OS RNG bridge uses Linux `getrandom`, checks failures, and has
thread-local error state. BiT's random-number callback is replaced by OS entropy;
its official SHAKE branch and algorithm code remain unchanged. KAT executables,
ICCS auxiliary hash files and deterministic DRNG implementations are not linked.

## Reproduce in WSL

From the repository root, through the project NGCC commands or directly within
the adapter harness:

```sh
.runtime/tools/uv run --no-project --python 3.12 -- python ngcc-pilot/adapters/signatures/fetch.py
.runtime/tools/uv run --no-project --python 3.12 -- python ngcc-pilot/adapters/signatures/build.py
```

The fetch script is also usable through Windows `uv`; C is built and tested only
in WSL. DOVE includes RAR5 files which Ubuntu's installed 7z could list but could
not decompress. Windows `C:/Program Files/7-Zip/7z.exe` successfully unpacked
the source for inspection; `evidence/dove-unpack-windows.log` records that step.

`build.py --algorithm BiT` (or `COMPASS-SIG`, `DARTS`) rebuilds one recipe.
The script extracts missing selected sources from the locked ZIP, verifies
existing source bytes against that ZIP, explicitly lists
translation units, isolates all symbols except the ABI getter, and runs each
primitive check in a subprocess with a 120-second bound. It records actual GCC
flags, compiler/platform, source and module hashes, and stdout/stderr in
`evidence/`. No private key or generated signature contents are written to logs.

## Delegated task and integration handoff

Task: `top10-signatures`; target stage: Primitive. Exclusive owned directory:
`adapters/signatures/`, plus the authorized signature ZIPs and extracted source
under `upstream-top10/signatures/`. Exact URLs, hashes, identities, getters,
parameter paths and sizes are machine readable in `sources.json` and `result.json`.
The build recipes are an executable task specification for later agents.

There are no algorithm implementation patches. `result.json` is the registration
proposal consumed by the integration agent. EVP and TLS are `not_run` here;
their separate project-level evidence is authoritative. Primitive success alone
does not enable a TLS benchmark profile. Private TLS codepoints/OIDs are assigned
centrally by the integration layer.
