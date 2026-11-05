# NGCC-PQC-TLS initial adapter kit

> **Latest integration:** all 34 signature and 41 KEM submissions now have Reference C ABI adapters.
> 51 use the official ICCS path and are explicitly labelled; 24 retain non-ICCS paths.
> Upstream defects and failed runtime diagnostics are recorded independently of experimental registration.
> See [ICCS adapters](adapters/iccs/README.md), [the current inventory](reports/full-reference-inventory.md),
> and `registry.json`. Earlier exclusion policies below are historical.
> For current TLS availability, certificate diagnostics and real network-preset experiments,
> see [the all-algorithm TLS audit](reports/all-algorithm-tls-audit.md).

> **Current integration:** start with [the full 75-algorithm result matrix](reports/full-reference-inventory.md), `registry.json`
> and [the current integration guide](../native/ngcc/README.md). The sections
> below describe the historical five-algorithm pilot. All 34 signature and 41 KEM archives,
> plus 9 separately classified key-exchange archives, have now been downloaded and hashed.
> Current policy requires official Reference C, excludes ICCS and optimized paths, and does not apply the pilot's
> Aigis algorithm repairs. Both Aigis algorithms are now adapted from the unmodified official Reference SHA3 sources;
> known defects are recorded separately and do not exclude functional TLS adaptation. Follow the current integration guide for WSL reproduction.
> The old optimized BIKE module and its historical TLS results are no longer eligible.

Five official NGCC submission ZIPs, five Reference C adapters, a reproducible
build/primitive harness, and implementation tasks for the existing TLS project.

**Completed:** source download and locking, C shared-library build, functional
primitive checks, explicit Aigis implementation patches with targeted ASan checks.

**Not completed:** liboqs/provider registration, EVP integration, certificate
integration, real NGCC TLS handshakes, or changes to the GitHub repository.

Start with [the complete Chinese plan](NGCC_TLS_Adaptation_Plan.md).

## Run in Linux or WSL x86-64

```sh
python3 harness.py all
```

Requires Python 3, GCC, binutils, and Linux libc/pthreads. `-march=native` is
intentional; compile on the target machine. The Python/GCC build is verified;
the optional CMake configuration is supplied but not executed in this environment.

The full archive contains the five untouched official ZIPs under `downloads/`.
`unpack` reconstructs `upstream/`; build copies receive patches, originals remain
unchanged. All source URLs, hashes, parameter choices, ABI metadata, experimental
TLS reservations, and known issues are recorded in `pilot.json`.

## Contents

- `include/ngcc_adapter.h`: byte-oriented ABI and descriptor.
- `adapters/`: three independently owned directories covering the five algorithms.
- `harness.py`: inspect, fetch, unpack, build, test, all.
- `reports/primitive-results.json`: actual functional results; EVP/TLS remain not_run.
- `logs/`: build provenance and targeted adapter checks.
- `agent-harness/`: instructions and a reusable single-algorithm task template.
- `integration/`: exact target-project changes and staged TLS acceptance tasks.

No private keys or shared secrets are included in the evidence logs. Generated
native binaries and extracted source trees are omitted from the distribution;
reconstruct them from the locked official ZIPs using the commands above.
