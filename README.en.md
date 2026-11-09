# NGCC-PQC-TLS

A local demonstration and experimentation platform for post-quantum TLS. It integrates NGCC and NIST algorithms with OpenSSL + OQS, Tongsuo, and openHiTLS, comparing real TLS 1.3 handshakes, application transfers, cryptographic CPU time, and transport timings.

[中文](README.md) · [Portable deployment](docs/portable-deployment.md) · [Financial payloads](docs/financial-business/README.md) · [CPU measurement](docs/benchmark/tls-crypto-cpu-measurement.md)

## Features

- **Business settings:** synthetic enterprise-payment, clearing-data, and risk-interface payloads; JSON previews, payload granularity and size controls, saved datasets, and reuse.
- **TLS settings:** backend, pure-PQC or hybrid mode, signature and KEM parameters, and supported network conditions. Execution uses combinations qualified for the selected backend.
- **Real experiments:** a serial worker opens a new TLS connection for each repeat and retains negotiated parameters, certificate facts, application confirmations, and sample evidence.
- **Results:** three tabs for chart comparison, stage analysis, and detailed data; heatmaps, multiple CDF curves, baselines, P50/P95, and CSV/JSON exports.
- **CPU instrumentation:** handshake KeyGen, Encaps, Decaps, and CertificateVerify Sign / Verify measurements, with separate CPU and transport bar charts.
- **Status display:** live progress during execution; a four-field summary replaces progress in the same position when the experiment ends.

The platform uses synthetic data for local research and demonstrations. It does not connect to live payment systems or perform actual payment, clearing, or risk decisions.

## TLS backends and algorithms

| Backend | Workbench modes | Available networks |
| --- | --- | --- |
| OpenSSL + OQS | Pure PQC, hybrid | Local, added delay, constrained |
| Tongsuo TLS | Pure PQC | Local |
| openHiTLS | Pure PQC | Local |

The NIST catalog contains 23 parameter sets across ML-KEM, ML-DSA, SLH-DSA, Falcon, and HQC. Qualified native runtimes use the selected TLS library's ML-KEM, ML-DSA, and SLH-DSA implementations. Falcon, HQC, and NGCC algorithms use registered shared reference modules. Consult the selection page and build/validation reports for the actual implementation, version, and supported pairs.

Registration, primitive validation, a successful TLS handshake, and successful application transfer are separate states. Catalog membership does not establish that every TLS combination has been validated.

Build and integration guides: [NGCC](native/ngcc/README.md), [NIST](native/nist/README.md), [OpenSSL + OQS](native/tls_reference/README.md), [Tongsuo](native/tls_tongsuo/README.md), and [openHiTLS](native/tls_hitls/README.md).

## Start an existing WSL installation

This entry point requires the project's prepared toolchain, cryptographic runtimes, network helper, and runtime binding. Compile, run, and test C code inside **WSL Ubuntu 24.04**.

From the repository root:

```bash
./experiment.sh start
./experiment.sh status
./experiment.sh restart
./experiment.sh stop
```

On Windows, use **PowerShell 7**; the launcher forwards the action to the bound WSL distribution:

```powershell
./experiment.ps1 start
./experiment.ps1 status
./experiment.ps1 restart
./experiment.ps1 stop
```

Open **http://127.0.0.1:19528** and use the account generated for that instance. `status` reports the local credentials-file location. Port `19527` belongs to the original framework baseline, rather than the experiment workbench.

`restart` safely stops the instance, updates required resources, and starts it again. Active experiments receive cancellation requests and must reach a terminal state before shutdown. `stop` preserves accounts, datasets, and results. Installing framework dependencies with `just install`, or copying the source tree, is insufficient to prepare the cryptographic and network runtimes. See the [WSL lifecycle guide](docs/phase1/USAGE.md); its older experiment-interface sections are historical documentation.

## Deploy on another computer

Obtain `ngcc-portable-linux-amd64.tar.gz` and its adjacent `SHA256SUMS` for the intended source revision. The bundle contains application source, public cryptographic runtimes, build/validation records, and third-party notices. A new instance generates its own account, database, and private keys.

| Host | Runtime |
| --- | --- |
| Linux x86_64 | Docker Engine / Compose v2, with kernel network namespaces and netem support |
| Windows x86_64 | The Linux/Docker environment inside WSL2 Ubuntu |
| Intel / Apple Silicon Mac | The supplied Lima / QEMU x86_64 Linux VM configuration |

Prepare uv, Docker Engine, and Compose v2 on Linux/WSL. Mac prerequisites are documented in the [deployment guide](docs/portable-deployment.md). In the directory containing the bundle and checksum file:

```bash
sha256sum -c SHA256SUMS
mkdir ngcc-runtime
tar -xzf ngcc-portable-linux-amd64.tar.gz -C ngcc-runtime
cd ngcc-runtime/app
bash install.sh --bundle ../../ngcc-portable-linux-amd64.tar.gz
bash experiment-portable.sh login
```

On Mac, replace the checksum command with `shasum -a 256 -c SHA256SUMS`. Open `http://127.0.0.1:19528` after installation.

```bash
bash experiment-portable.sh status
bash experiment-portable.sh start
bash experiment-portable.sh stop
bash experiment-portable.sh logs
```

Initial installation downloads base images and locked Python/Node dependencies. The runtime artifact targets **linux/amd64**. Apple Silicon uses x86_64 emulation, so its timings are not directly comparable with native x86 hardware. Linux namespace-isolated startup, real experiments, and restart have been tested; consult the delivered package's report for Docker image-build and physical Mac validation status.

### Local delivery artifacts

The complete runtime generated on 2026-11-09 uses code revision `708a52f` and is stored locally at:

```text
dist/ngcc-pqc-tls-master-708a52f-20261109/
```

This directory contains the runtime archive, source snapshot, `DEPLOY.md`, `SHA256SUMS`, checksums for the full delivery, and isolation-test reports. These are local build outputs and are not downloaded by cloning the repository. Each later artifact is identified by its own `manifest.json` and deployment instructions.

The [portable guide](docs/portable-deployment.md) describes the base exporter, whose historical inventory covers the older OpenSSL runtime. A complete three-backend artifact additionally needs native OpenSSL, Tongsuo, openHiTLS, NIST modules, and their reports. The delivery directory above includes the `BUILD-PACKAGE.py` used to add these public runtime files.

## Experiment workflow

1. **Prepare data:** choose a business scenario and save or reuse a dataset. Each dataset contains 100 messages, with a maximum raw size of 3072 B per message. Configure 1–100 target calls per combination.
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

Use **uv** for Python dependencies and scripts, **pnpm** for the frontend, and **just** for standard commands. In the prepared WSL development environment:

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
deploy/phase1/                       Existing WSL instance lifecycle
deploy/portable/                     Cross-host installation and container/VM configuration
tests/                               Unit, integration, and browser checks
docs/                                Methods, development guides, validation records
```

## License and attribution

The application framework is based on [FastSoyAdmin](https://github.com/sleep1223/fast-soy-admin) and [SoybeanAdmin](https://github.com/soybeanjs/soybean-admin), retaining their attribution and licenses. See [LICENSE](LICENSE) for the repository license. TLS libraries, NGCC/NIST modules, and dependencies retain their respective upstream licenses and notices, which are also included in the runtime package.
