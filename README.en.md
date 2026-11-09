# NGCC-PQC-TLS

A local demonstration and experimentation platform for post-quantum TLS. It integrates NGCC and NIST algorithms with OpenSSL + OQS, Tongsuo, and openHiTLS, comparing real TLS 1.3 handshakes, application transfers, cryptographic CPU time, and transport timings.

[中文](README.md) · [Deployment guide](docs/portable-deployment.md) · [Financial payloads](docs/financial-business/README.md) · [CPU measurement](docs/benchmark/tls-crypto-cpu-measurement.md)

## Features

- **Business settings:** fixed synthetic payment, clearing and risk workloads; JSON previews, exact UTF-8 sizes, immutable saved datasets, and reuse.
- **TLS settings:** backend, pure-PQC or hybrid mode, signature and KEM parameters, and supported network conditions. Execution uses combinations qualified for the selected backend.
- **Real experiments:** one worker traverses TLS cases sequentially. Each business cycle uses one fresh connection, one persistent connection, or eight persistent connections according to its workload, retaining real negotiated facts and acknowledgements.
- **Results:** full business-cycle observations or legacy stage analysis, with baselines, P50/P95 and CSV/JSON exports. Legacy heatmaps, CDF curves and stage measurements remain readable.
- **CPU instrumentation:** handshake KeyGen, Encaps, Decaps, and CertificateVerify Sign / Verify measurements, with separate CPU and transport bar charts.
- **Status display:** live progress during execution; a four-field summary replaces progress in the same position when the experiment ends.

The platform uses synthetic data for local research and demonstrations. It does not connect to live payment systems or perform actual payment, clearing, or risk decisions.

## TLS backends and algorithms

| Backend | Workbench modes | Available networks |
| --- | --- | --- |
| OpenSSL + OQS | Pure PQC, hybrid | Local, added delay, constrained |
| Tongsuo TLS | Pure PQC | Local |
| openHiTLS | Pure PQC | Local |

The three new fixed financial workloads currently support local networking only; added-delay and constrained networks remain available for legacy experiments. Per-handshake CPU tracing is not yet collected by the new persistent client, so missing values retain their reasons. Existing legacy CPU tracing is unchanged.

The NIST catalog contains 23 parameter sets across ML-KEM, ML-DSA, SLH-DSA, Falcon, and HQC. Qualified native runtimes use the selected TLS library's ML-KEM, ML-DSA, and SLH-DSA implementations. Falcon, HQC, and NGCC algorithms use registered shared reference modules. Consult the selection page and build/validation reports for the actual implementation, version, and supported pairs.

Registration, primitive validation, a successful TLS handshake, and successful application transfer are separate states. Catalog membership does not establish that every TLS combination has been validated.

Build and integration guides: [NGCC](native/ngcc/README.md), [NIST](native/nist/README.md), [OpenSSL + OQS](native/tls_reference/README.md), [Tongsuo](native/tls_tongsuo/README.md), and [openHiTLS](native/tls_hitls/README.md).

## Installation and operation

### Requirements

The runtime package targets **linux/amd64**. Prepare the environment for your operating system:

| Operating system | Required environment |
| --- | --- |
| Linux x86_64 | uv, Docker Engine, Compose v2, kernel network namespaces and netem |
| Windows x86_64 | WSL2 Ubuntu with the Linux/Docker environment above; run the commands inside WSL |
| Intel / Apple Silicon Mac | uv, Lima, QEMU, lima-additional-guestagents, and the supplied x86_64 Linux VM configuration |

Initial installation downloads base images and locked Python/Node dependencies. Apple Silicon uses x86_64 emulation, so its timings are not directly comparable with native x86 hardware. See the [deployment guide](docs/portable-deployment.md) for system dependency setup.

### Install

Obtain `ngcc-portable-linux-amd64.tar.gz` and run the following commands in the directory containing it:

```bash
mkdir ngcc-runtime
tar -xzf ngcc-portable-linux-amd64.tar.gz -C ngcc-runtime
cd ngcc-runtime/app
bash install.sh --bundle ../../ngcc-portable-linux-amd64.tar.gz
bash experiment-portable.sh login
```

Open **http://127.0.0.1:19528** and sign in with the instance account shown by `login`. The first run creates the local account, database, and private keys.

### Operate

From the `app` directory used during installation:

```bash
bash experiment-portable.sh start
bash experiment-portable.sh status
bash experiment-portable.sh stop
bash experiment-portable.sh logs
bash experiment-portable.sh login
```

Stopping services preserves datasets and experiment results. See the [deployment guide](docs/portable-deployment.md) for installation options, data locations, and troubleshooting.

## Experiment workflow

1. **Prepare data:** payment has 100 instructions (1,024 B each), clearing 1,000 entries (2,048 B each), and risk 2,000 independent queries (512 B each). Save one immutable dataset. Full-cycle sampling is configured under TLS test methodology, defaulting to five repetitions. These are project experiment specifications, not industry requirements.
2. **Configure TLS:** select a backend, mode, signature and KEM parameters, and supported network conditions. Certificate, group, and implementation metadata are retained for pure-PQC and hybrid runs.
3. **Run:** the worker executes serially. Progress is visible while active; reopen the experiment-group URL to inspect results later.
4. **Analyze:** use the three result tabs for comparisons, CPU/transport bar charts, and individual samples. Filter cases, select a baseline, or export CSV/JSON.

| Preset | Added delay per direction | Rate per direction | Random loss |
| --- | ---: | --- | ---: |
| `local` | 0 ms | Unlimited | 0% |
| `delay20` | 20 ms | Unlimited | 0% |
| `limited` | 50 ms | 10 Mbit/s | 1% |

Availability depends on the selected backend and installed network helper. Impaired-network experiments require kernel netem support.

## CPU and transport measurements

| CPU operation | Endpoint | Scope |
| --- | --- | --- |
| KeyGen | Client | Handshake ephemeral-key generation |
| Encaps | Server | Key encapsulation |
| Decaps | Client | Key decapsulation |
| Sign | Server | TLS CertificateVerify signing |
| Verify | Client | TLS CertificateVerify verification |

Measurements use thread CPU time around actual cryptographic API calls, including algorithm work and API-dispatch overhead. Certificate issuance, long-term key generation, and certificate-chain validation are excluded from these handshake-authentication CPU metrics. The three hybrid key-establishment metrics explicitly measure **combined PQC and classical CPU work**.

CPU measurements and elapsed TCP/TLS/application-exchange timings have separate distributions and cannot be added into one total. Each metric has its own P50/P95. Raw CPU nanoseconds and collection metadata are available in detailed evidence and JSON. Historical experiments without CPU traces remain missing; a new run is required to obtain new observations.

See the [measurement method](docs/benchmark/tls-crypto-cpu-measurement.md) and [real API/worker validation](docs/benchmark/cpu-runtime/README.md) for supported scopes, limitations, and evidence.

## Development and checks

The backend uses FastAPI/Python, Tortoise ORM, and Redis. The frontend uses Vue 3, TypeScript, Vite, Naive UI, and ECharts. Cryptographic adapters and network experiments use the Linux toolchain.

Use **uv** for Python dependencies and scripts, **pnpm** for the frontend, and **just** for standard commands. After preparing development dependencies, run these commands in Linux (use WSL on Windows):

```bash
just --list
just install
just fmt
just check
```

Select checks appropriate to the change:

```bash
just --justfile tests/benchmark/Justfile results-check
just --justfile tests/benchmark/Justfile ui-check
just --justfile deploy/portable/Justfile check
```

`just --justfile tests/benchmark/Justfile results-cpu-live` creates fresh synthetic test experiments on the running, bound instance. Maintainers should follow the [validation instructions](docs/benchmark/cpu-runtime/README.md).

Read [AGENTS.md](AGENTS.md) and the [engineering conventions](docs/standard/index.md) before contributing. [docs/](docs/) also retains framework tutorials and historical experiment records; use them together with current code and the relevant project-specific guides.

## Layout

```text
app/business/pqc/                    Experiment APIs, application adapters, domain services
benchmark/                           Execution, transport, CPU traces, statistics, exports
profiles/tls/                        TLS backends, profiles, certificate material, gateways
native/                              C adapters, NIST modules, cryptographic builds
ngcc-pilot/                          NGCC registries, module ABI, reference integrations
web/src/features/benchmark/          TLS settings, results, generic data settings
web/src/features/financial-business/ Synthetic financial payloads and dataset UI
worker/                              Background workers
tools/                               Contracts and shared utilities
deploy/phase1/                       WSL service lifecycle
deploy/portable/                     Cross-host installation and container/VM configuration
tests/                               Unit, integration, and browser checks
docs/                                Methods, development guides, validation records
```

## License and attribution

The application framework is based on [FastSoyAdmin](https://github.com/sleep1223/fast-soy-admin) and [SoybeanAdmin](https://github.com/soybeanjs/soybean-admin), retaining their attribution and licenses. See [LICENSE](LICENSE) for the repository license. TLS libraries, NGCC/NIST modules, and dependencies retain their respective upstream licenses and notices, which are also included in the runtime package.
