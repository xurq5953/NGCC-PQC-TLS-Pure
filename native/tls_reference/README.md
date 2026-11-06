# Reference TLS backend

## Native NIST selection in OpenSSL and Tongsuo

Build the native-enabled runtime from the WSL repository root. Use
`native/tls_tongsuo/Justfile` in the same commands for Tongsuo.

```sh
J=.runtime/tools/just
$J --justfile native/tls_reference/Justfile nist build
$J --justfile native/tls_reference/Justfile nist provider
$J --justfile native/tls_reference/Justfile nist transport
$J --justfile native/tls_reference/Justfile nist verify
```

These targets build separate `.runtime/tls-reference-native` and
`.runtime/tls-tongsuo-native` installations. Each TLS library uses its default
provider for all ML-KEM, ML-DSA and SLH-DSA parameters. Both releases already
implement SLH-DSA primitives; the build registers the project's twelve private
TLS SignatureScheme IDs with the default provider. The bridge supplies Falcon
and HQC from the project's five pinned Reference modules and loads the same
NGCC modules on either stack.

`nist verify` checks exclusive EVP provider ownership for each NIST algorithm,
issues CA and leaf certificates, checks the negotiated group and CertificateVerify
code, and transfers application data with curl and Nginx. It covers all 23
NIST parameters with ML-KEM-768 and ML-DSA-65 as pairing partners, the three
configured hybrid groups, an ECDSA hybrid control, and five NGCC pairs.
Additional combinations can be repeated as
`nist verify --pair SIGNATURE_ID KEM_ID`. The resulting allowlist contains the
default checks and the pairs requested in that run.

The experiment runtime selects the native generation after successful qualification
and validation of its build and test report hashes. The original Reference-only
prefix and its existing tools remain available for reproducibility. Each provider
report records the canonical ID, TLS name, code point, implementation source
and implementation version. Shared modules include their SHA-256 digest.
The provider report also records oqs-provider 0.11.0 and liboqs 0.16.0 after
comparing the loaded provider's build information against the locked sources.

Loopback experiments work with the native OpenSSL prefix immediately. Network
presets that use Linux namespaces also require the installed fixed network
helper to advertise `tls_reference_native: true`. With an older helper the
worker uses loopback for `local` and explains the required update for delay/loss
presets. To enable those presets on an existing WSL installation, review
`scripts/network_lab/helper.sh`, finish any active network leases, then run
`sudo .runtime/tools/just --justfile scripts/network_lab/Justfile update-script-reviewed`
from the repository root. This recipe updates the installed helper script.

## Reference-only implementation

Current NGCC policy also accepts explicitly labelled official ICCS Reference C
modules. All 75 NGCC signature/KEM modules are registered alongside 23 NIST
parameters. Build/ABI adaptation is independent of upstream functional and
security diagnostics; failed NGCC diagnostics stay in reports and remain
selectable as experimental integrations. NIST verification policy is unchanged.
The menu marks ICCS and does not assign it a security category. Experimental
certificate preparation runs in isolated processes; missing/failed materials
do not block unrelated gateway listeners. See `ngcc-pilot/adapters/iccs/README.md`.

This backend keeps algorithm selection separate from the TLS library and the
protocol mode. It installs into `.runtime/tls-reference/install`, leaving the
original `.runtime/crypto/install` runtime intact. Builds, probes and C programs
run in WSL. Sources and object files are staged on the WSL filesystem for speed.

## Protocol definitions

The hybrid mode uses the existing wire groups from
[RFC 10024](https://www.rfc-editor.org/rfc/rfc10024.html), published as an IETF
Proposed Standard in August 2026:

| KEM | Classical component | TLS NamedGroup | IANA value |
| --- | --- | --- | --- |
| ML-KEM-768 | X25519 | X25519MLKEM768 | 0x11ec |
| ML-KEM-768 | secp256r1 | SecP256r1MLKEM768 | 0x11eb |
| ML-KEM-1024 | secp384r1 | SecP384r1MLKEM1024 | 0x11ed |

The OQS provider's existing implementations perform these combinations. The
adapter never invents a group, concatenates secrets itself, or replaces the
selected KEM with a different KEM. Other KEMs remain usable in the pure PQC mode
when their Reference adapter and TLS handshake pass. Their private TLS
codepoints remain experimental. The security-level filter describes the PQC
component's declared NIST category; classical security bits are kept separate.

RFC 10024 defines hybrid key agreement; it does not require two authentication
signatures. The signature selection controls TLS CertificateVerify. Pure PQC
mode additionally requires a PQC leaf certificate and a PQC CA chain. A PQC leaf
signed by an ECDSA CA is not accepted as an entirely PQC authentication chain.

## Implementation policy

`build.py` verifies the existing lock's OpenSSL source archive and configures
OpenSSL 3.5.9 with `no-asm no-ml-kem no-ml-dsa no-slh-dsa`. Disabling its built-in
PQC implementations prevents the TLS stack from bypassing the selected official
Reference C modules.

`provider.py` uses the locked liboqs 0.16.0 / oqs-provider 0.11.0 sources. All
bundled liboqs PQC implementations are disabled. Its OQS constructors instead
load the verified ABI modules declared by `native/nist/registry.json` and
`ngcc-pilot/registry.json`. Runtime CPU dispatch is disabled, the compilation
target is generic, and hash/AES helper calls use the same no-assembly OpenSSL.
The build audits compilation commands for optimized instruction flags,
assembly, and accidental bundled PQC source files.

The two Aigis modules preserve the unmodified official Reference SHA3 sources.
Their successful normal round trips permit functional TLS integration; known
upstream defects and failed diagnostics stay in the algorithm evidence. The
bridge preserves `euf_cma=false` / `ind_cca=false` instead of claiming those
security properties from functional success. These metadata flags do not
disable functional TLS registration.

An integration patch guards oqs-provider's OpenSSL-version-based ML-KEM
suppression with `OPENSSL_NO_ML_KEM`. This lets the provider supply ML-KEM when
OpenSSL's own ML-KEM was explicitly removed; it does not change the algorithm
or protocol. A second adapter reuses OpenSSL's existing standard PQC OID records
and exposes the corresponding provider algorithm aliases for certificate
encoding, decoding and signing. It avoids treating existing OID metadata as an
available native algorithm. The generator also omits automatic historical hybrid combinations
and keeps only the three existing RFC 10024 groups.

## SM2

The portable OpenSSL build supports SM2 signing and verification through EVP.
`probe.py` verifies a real signature and rejects an altered message. The same
probe checks that `sm2sig_sm3` is not accepted as a TLS SignatureScheme by this
locked OpenSSL/OQS stack. SM2 remains listed in the UI with a concise unavailable
reason. EVP support is not reported as TLS support.

[RFC 8998](https://www.rfc-editor.org/rfc/rfc8998.html) is an informational
specification for an SM TLS 1.3 profile (including SM2, SM3 and SM4). It is not
TLCP, and neither protocol is silently substituted for ordinary TLS 1.3. Future
TLS backends can register their actual support independently. See also the
[OpenSSL SM2 EVP documentation](https://docs.openssl.org/3.5/man7/EVP_PKEY-SM2/).

## Commands

From the repository root in WSL:

```sh
.runtime/tools/just --justfile native/tls_reference/Justfile build
.runtime/tools/just --justfile native/tls_reference/Justfile provider
.runtime/tools/just --justfile native/tls_reference/Justfile probe
.runtime/tools/just --justfile native/tls_reference/Justfile handshake
.runtime/tools/just --justfile native/tls_reference/Justfile application
.runtime/tools/just --justfile native/tls_reference/Justfile check
```

The provider command uses registered Reference C adapters. NGCC adapters whose
runtime checks fail remain selectable as experimental integrations, with their
diagnostics retained. Registration alone is not a verified TLS result.
These commands do not restart any service. Build reports contain artifact
hashes and the implementation policy. Heavy runtime verification is called only
after an experiment starts; the page catalog is a cheap declaration.
Stop any service using this prefix before rebuilding the provider: replacing a
shared library while it is mapped by a running process can invalidate that process.

`handshake` tests every included signature with ML-KEM-768, every included KEM
with ML-DSA-65, and all three RFC 10024 groups. Each signature receives a same
algorithm PQC CA and leaf certificate. Its successful IDs are written to
`provider-build-report.json.tls_available_ids`; merely compiling a module does
not make it available in TLS. `application` reuses those test certificates for
fresh HTTPS transfers through the separately built curl and Nginx binaries,
checking the actual negotiated group and forbidding session reuse.

`validation-report.json` links the exact provider, handshake and application
reports by SHA-256 and lists the algorithm IDs that passed both verification
stages. Application verification refuses stale handshake evidence from a
different provider build. Failed algorithms retain their registry IDs, stages
and diagnostic reasons; a successful module build alone is not TLS support.

The isolated OpenSSL build raises the bounded default certificate-list limit
from 100 KiB to 4 MiB for large Reference public keys (including DOVE and VDOO).
The build report records the original/adapted header hashes. No algorithm or
TLS wire encoding is changed; oversized KEM public keys still cannot fit the
16-bit KeyShare field.

The full retained audit is in
`ngcc-pilot/reports/all-algorithm-tls-audit.md`. Reproduce its stages with
`tests/benchmark/Justfile reference-audit certificates`, `preflight`, `run`,
`verify-networks`, and `summary`. Full network checks use the installed
network-lab-2 helper and verify both directions of the actual netem settings,
fresh TLS connections, confirmed messages and lease cleanup. `run --local-only`
limits an audit to the local preset. With no helper, only loopback is available.
The reviewed helper update changes only the existing root-owned script; its
receipt is `ngcc-pilot/reports/network-helper-update.json`.

The samples API exposes the raw tc `loss-random` field as `loss_random` so the
normal response boundary accepts loss presets. The retained raw observations
keep tc's original spelling. `tests/benchmark/Justfile network-ui` exercises all
three presets through the real UI, including sample details and response parsing.
