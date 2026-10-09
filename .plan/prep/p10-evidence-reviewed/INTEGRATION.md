# P10 gate preparation integration notes

This directory is a review copy only. `gates.py` was copied from the current
`deploy/phase1/gates.py`; the only intended behavior changes are strict private
evidence originals, byte-identical repository raw mirrors, and the G06
package output location/inventory. It is not registered as an executable gate
and this prep revision has not been run. The first formal attempt ended
`BLOCKED` during prerequisite checks before any P10 gate body started. The
reports deliberately set `formal_p10_pass` to false; this preparation does not
create or imply a P10 pass.

## Root-owned integration

The root integrator must copy/review these two modules into the fixed
`deploy.phase1` package and register `P10-G01` through `P10-G06` with the
existing Plan runner. Keep the helper boundaries fixed: gates load the
reviewed `GateChecks` report contract and read P01-P09 evidence only in G01;
release lifecycle and application reads go through `deploy.phase1.manager`,
`acceptance`, `namespace`, `assets`, and `config`. No generic service restart,
unowned process recovery, fallback success, or new Run creation is permitted
in G04.

The manager already defines the four clean-profile child actions
`demo-audit`, `reset-sentinel-seed`, `reset-boundary-probes`, and
`reset-sentinel-audit`. Each must return `status: "SAFE"`, a positive integer
`assertions`, `profile_id: "clean"`, `observations_only: true`,
`formal_p10_pass: false`, and `private_values_emitted: false`. The reset action
is the separate fixed `acceptance reset-demo --yes-test-data` command and must
return `status: "RESET"`, `reset_status: "reset"`, and its `removed_counts`.
The manager remains responsible for stop/restore, owner-marker checks, worker
lease checks, TLS checks, and bounded child cleanup.

## Gate sequence and evidence binding

G01 checks the frozen plan/index, prior P01-P09 evidence and scoped hashes,
environment lock, and release-source snapshot. It must not rerun those prior
formal plans or accept a matching but invalid evidence hash as correctness.

Every gate artifact has a private Linux original at the fixed
`gateway.RUNTIME/p10-evidence/<PLAN_GATE_RUN_ID>/` path. The run directory is
canonical, current-owner, mode `0700`; each original is a single-link regular
file with mode `0600`. `_write_artifact` writes and re-reads this original
first, then rejects known private material before publishing a byte-identical
copy into the Plan runner's repository raw directory. The raw copy is checked
for canonical path/inode, owner, single link, size, and SHA-256, but its mode
bits are not trusted because this repository is on Windows drvfs. The copy
contains only the gate's sanitized summary, not private runtime contents. The
`p10-evidence` tree is outside demo database reset scope and must never be
removed by G05.

G02 starts the exact `main` profile, performs the two real TLS health Runs,
creates one authenticated 1000-item Dataset/Run, proves the same Run reaches
`CANCELLED` through normal stop preparation, then stops and restarts `main`.
It compares the same health Run IDs, Dataset digest, and result fingerprints
after restart, and leaves its own healthy `main` manager for G03. The original
listener identities on ports 16379, 19999, 19527, 18443, and 19443 must remain
unchanged.

G03 calls `namespace.run_offline_demo()` once. It consumes the returned
`OBSERVED`-only result, exact three Run/two Dataset IDs, sanitized browser and
ORM projection, screenshot/source hashes, no-egress observations, restoration
facts, and the separate `missing_resource_refused` result from the real asset
manifest loader. It writes the sanitized G03 result for G04. The required
missing-resource check uses a unique private incomplete staging tree and the
actual manifest validator; it must not move or damage the published assets.

G04 reads that same G03 artifact and issues one private fixed-ID request to the
clean-profile `demo-audit` action. It must independently reread the exact
projection file, browser receipts, screenshot bytes, frozen P08 source and
evidence digests, and database Run/Dataset/result/acceptance/attempt facts.
It compares those facts with the canonical projection hash and then restores
the same `main` profile. The two repeated history views are GET-only; the
database fingerprints must be unchanged. This gate does not add a repeated
POST or claim a `duplicate=true` result.

G05 seeds one deterministic synthetic foreign-owner Dataset sentinel, probes
only fixed private sentinels for empty/root/symlink/foreign-database/active
worker boundaries, invokes the actual guarded reset, and verifies that only
the generated actor's marked data was removed. It retains the actor, default
users/roles, foreign sentinel, source, evidence, and all unrelated data. Reset
must fail closed if the exact manager, worker lease, process, or path boundary
cannot be proved.

G06 packages only frozen explicit source/runtime allowlists, license texts,
operator documents, and prepared release assets. It uses
`deploy.phase1.package_material.iconify_license_provenance()` and its byte
serializer for the source-declared `@iconify/json` license metadata. The
canonical bytes are added as `provenance/iconify-license-provenance.json` and
their exact SHA-256 is recorded in the private G06 inventory. G06 requires the
fixed nine Iconify prefixes, exact package version and pnpm integrity, source
metadata URLs matching their declared `info` fields, and collection, info,
license, asset-manifest, and tree digests matching the prepared bytes. This
provenance preserves what the included package itself declares; it does not
infer a license from collection names. The asset manifest is
archived at runtime/p10-assets/manifest.json; distribution files are copied
from the validated prepared assets. Runtime allowlist entries must come only
from deploy/phase1/public-runtime/, never private .runtime data. The raw
.plan/environment.lock.json is not packaged because it contains private
absolute paths. G06 instead synthesizes
provenance/environment-lock-summary.json with schema
P10_G06_SANITIZED_PROVENANCE_1, project/version/status/platform, the raw
lock digest, a digest of the native-artifact hash inventory,
portable_to_new_machine: false, and
offline_from_scratch_compilation: NOT_VERIFIED. The archive is generated and
mode-checked at a strict `0600` private Linux runtime original before streaming
to the repository raw evidence mirror. The inventory records the private
original SHA, published-copy SHA, logical private runtime path, and each
filesystem boundary; the two hashes must match. The archive artifact path
returned to the Plan runner remains repository-relative. The mirror copy is
verified by inode, owner, single-link, and SHA checks and does not rely on
POSIX mode bits. The archive is bound to Ubuntu 24.04 WSL and the frozen
prepared frontend; it does not claim
portability to a new machine or prove offline-from-zero compilation.
Database files, credentials, tokens, private keys, caches, logs, and
environment files remain excluded. Actual private PEM blocks and bearer
credentials must be rejected while harmless source names such as settings.ts
or token-validation modules remain packageable. The same content scan covers
every archived source, runtime, documentation, and prepared asset leaf.

Before packaging, G06 recomputes the exact source-file path set from the same
fixed roots, explicit files, license files, and source suffixes as
`p10-package-reviewed/allowlist_generator.py`, then requires equality with
`source-files.json` paths. The bounded roots are `app`, `contracts/v1`,
`deploy/phase1`, `deploy/pqfin-base/crypto`, `deploy/pqfin-base/tls`,
`migrations`, `native`, `profiles/tls`, `scripts/bootstrap`, `tests/native`,
`tools`, `web/build`, `web/packages`, `web/public`, `web/src`, and `worker`.
The fixed suffix set and explicit-file/license list are mirrored in
`gates.py`; `deploy/phase1/public-runtime` and private/generated directories
are excluded from the source walk. Missing roots, symlink directories or
source candidates, denied private-material suffixes, omitted files, and
unreviewed extra paths fail closed. This covers `tools/contracts`,
`contracts/v1`, the P08 browser/runtime helpers, and the required release
entrypoint files (`Justfile`, `__init__.py`, `cli.py`, `entrypoint.py`,
`worker.py`, `run.sh`, and `web.conf.template`) without a repository-wide
walk. Per-row SHA, license-reference, canonical-path, regular-file, and
private-content checks still run for every retained row. The generator's
license map remains authoritative, including the new PQMagic license at
`deploy/phase1/licenses/pqmagic-LICENSE.txt`.

Tar modes are fixed by package path: the `openssl`, `curl`, and `nginx`
executables plus `pqfin-native`, `pqfin-aigis-native`, and `pqfin-kem-native`
are `0755`; every packaged `.sh` entrypoint is `0755`. Shared libraries,
configuration, `Justfile`, manifests, source, documentation, and static web
assets are `0644`. `Justfile` is a recipe file invoked with `just --justfile`;
it calls `bash run.sh`, and is not itself an executable. This prevents the
package writer from flattening executable runtime artifacts to `0644` while
preserving read-only modes for data and source. The completed archive is read
back to verify exact modes and presence of all six fixed native executables.

If a G02 or G03 operation raises, the gate may retain a separate private
`P10-G0X-diagnostics.json` artifact containing only the exception class and
bounded traceback frame file/function/line records. Repository files are
reported relative to the bound root and external frames by basename; exception
messages, locals, request bodies, and credential values are never copied.
These diagnostics locate a failed step but do not change any gate assertion or
turn a failure into success.

## G04 public technical detail contract

The projection's `public_technical_details` is an ordered two-element array
for the exact classical and hybrid Runs. Each item has exactly
`source,run_id,packet_id,request_id,tls_profile_id,tls_facts,
certificate_public_facts,evidence_refs,dom_sha256`; `source` is
`visible_dashboard_DOM`. It must bind the packet/request pair parsed from the
visible `Run … · packet … · request …` detail to the same `run_id`. `tls_facts`
has exactly `actual_implementation,requested_tls_profile,gateway_tls_profile,
actual_group,tls_version,cipher,expected_group`; certificate facts have
exactly `server_name,public_key_type,issuer_signature_algorithm,
handshake_certificate_verify_algorithm,server_certificate_der_sha256,
ca_certificate_der_sha256,same_chain_for_both_profiles`. Each fact is an
explicit `{value,state,reason}` wrapper; unavailable values use `value: null`,
`state: "UNKNOWN"`, and a reason. Evidence references carry only
`kind,controlled_ref,sha256`. `dom_sha256` binds the captured public DOM fields
and evidence refs. The audit requires the actual negotiated group plus the
server and CA certificate DER digests to be visibly observed; other absent
fields remain explicit unknowns. The action re-reads the repeated-history
browser observation
and requires these records to match the canonical projection exactly. The
tamper Run is covered by the real artifact/database audit; it must not be
described as an expanded UI detail. No UI field can be interpreted as proof of
certificate verification unless the displayed evidence explicitly establishes
that fact.

## Verification boundary

This is prepared source, not an executable or acceptance result. Root still
needs to integrate it with the frozen runner, reconcile the exact G04
technical-detail schema with the namespace/browser observation producer,
confirm manager/action response compatibility, and run the authorized full
P10 gates serially after P08 is formally unblocked. No build, test, browser,
service, database, network, reset, package, or formal gate operation was run
for this preparation.
