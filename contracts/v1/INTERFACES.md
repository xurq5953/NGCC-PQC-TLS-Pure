# Contract 1.0.0 ownership and semantic assertions

Experiment control extension 1.1.0 adds management, selection, preview and Group/Case DTOs in experiment-fragments.json. Its DTOs require control_contract_version="1.1.0"; the bundle and existing Dataset/RunConfig/RunResult remain schema_version="1.0.0". No management field enters B05 or the signed payment payload. Unknown fields and simultaneous snake/camel aliases are rejected.

The server canonicalizes B/S/K/F leaves, validates the full selection, and saves every Case atomically before any execution. Request UUIDs are owner-scoped idempotency keys. A Case reserves a permanent Run UUID; MATERIALIZED inputs must reach READY before claiming execution. Group results paginate all Cases and keep null timings/reasons for unexecuted or uncertain observations. Dataset deletion preserves historical bytes and refuses active references. Security classification is versioned metadata backed by a controlled source token, separate from the unchanged security_claim shape.

The single entry is `schema.json`; `defs.json` supplies shared definitions.
Object fragments are merged deterministically. Python/TypeScript types are
generated from the entry, never maintained independently. Runtime data records
may change after a real build; schema version and byte encoding remain fixed.
All object fields are required unless explicitly omitted from `required`.
Nullable fields are explicit unknown/unmeasured values and carry reason_code.
Security objects reject extra fields, repeated JSON members and non-finite numbers.

Payment identifiers are printable ASCII 1..64 bytes (no whitespace/control).
They identify synthetic business entities, never paths. Controlled refs use
`controlled_ref`: a server-owned token mapped to files or endpoints; callers
cannot submit exec/url/cwd/library paths. Purpose is exact NFC, UTF-8 1..256
bytes, without NUL/CR/LF; no normalization, truncation or rounding on input.
Amount is an integer fen 1..10^12; bool/float are rejected. Dataset has 1..1000
unique records, sorted by ASCII payment_id when FROZEN; total <=10^15 and
digest is the exact B05 bytes. Draft digest is null; frozen digest is required.
Business seed is uint32 and is never a cryptographic seed.

Manifest triple is flat: algorithm_id, parameter_set_id, implementation_id.
Registration ID is `algorithm_id:parameter_set_id:implementation_id`. Baseline
registrations: `ecdsa:p256-sha256:openssl-auto`, `ml-dsa:65:liboqs-auto`,
`ml-kem:768:liboqs-auto`; independent candidate
`aigis-sig:mode2:pqmagic-ref` awaits P04. Manifest declares operations/formats,
length maxima, source/license and CPU requirements. Unknown size is null with
length_reason_code; no invented size is used for availability. Security claim
is null unless its original system/source is retained.

Effective capabilities are individual records, not a claim that TLS supports
each signature. available = declared && built && selftest_passed &&
runtime_compatible; if true, build_id/binary_sha256/implementation_evidence
are required. Explicit ref/avx2 request needs evidence of that actual choice;
auto/unknown stays visible. Signature selection rejects KEM, unknown triples
or unavailable records. TLS only uses the two independently verified Profiles.

Crypto task: schema_version/task_id/operation/flat algorithm triple/key_ref,
message_refs/signature_refs/ciphertext_ref/output_refs/iterations. Nullable
refs and empty arrays represent inapplicable fields, not missing fields.
keygen has no messages/signatures; sign_batch has 1..1000 messages;
verify_batch has equally many messages/signatures; benchmark alone has
iterations 1..10000; kem_roundtrip requires kind=kem. It can use an internal
ephemeral pair (null key/ciphertext refs), or a registered key pair and optional
controlled ciphertext_ref; supplied ciphertext requires its registered key.
At most one output ref names ciphertext, never a shared-secret output.
A runtime call uses only
the registered executable and controlled task/output roots. Final crypto
result: schema_version/task_id/operation/flat triple/status/exit_code/items,
key_refs/shared_secret_match/shared_secret_length/native_wall_ms/error.
PROCESSED exits 0 even if verify items valid=false; ERROR exits 2/3/4.
Each result item includes message_ref/signature_ref/valid/signature_actual_length,
buffer_capacity/sign_compute_ns/verify_compute_ns/timing_reasons/reason_code.
timing_reasons has separate sign_compute_ns/verify_compute_ns nullable reasons;
the decision reason_code is separate. Result native_wall_reason_code describes
only native_wall_ms. Actual length
must not exceed capacity or manifest/global bound. KEM never exposes a secret.
When a manifest bound is unknown, syntactic result validation still enforces
the global bound and actual capacity; the unknown size remains explicit in
the manifest. Availability continues to require a genuine build/self-test.
An empty invalid signature input can report actual length 0; a successful
sign_batch output must report positive length, capacity and output refs.
All five operations are resolved against declared and effective registries,
including keygen/KEM/benchmark. Runtime result validation compares the
submitted task identity, operation, cardinality and all original/output refs;
its error category must agree with exit code 2/3/4.

Run config snapshots dataset_digest/generator version, algorithm selection,
TLS profile, packet_size 1..100, concurrency=1, threads=1, fresh_per_packet,
connect_timeout_s=10, packet_timeout_s=120, run_timeout_s=600 and timing_policy.
One active Run; packet order sequential, no POST retry/redirect/proxy/insecure.
Payload creation/freeze/keygen/registration precede the batch timer. One
sign_batch per Run and one verify_batch per packet. Compute timing is integer
ns; batch/native/TLS observation is ms. TLS observation is cumulative curl
time_appconnect minus time_connect, never named KEM time. Null timings require
NOT_MEASURED or a specific failure reason; timings.reason_codes maps each of
its five timing names to an explicit nullable reason (measured values have
null reason). Accepted throughput is null for
zero/unknown elapsed time. Curve buckets count actual confirmed unique items.

Run states and item states use shared defs; Dataset never receives execution
states. Counts sum to total including pending while active; terminal Run has
pending=0. UNKNOWN stays distinct from rejection and acceptance. Attempt
records are separate, repeated attempts do not enlarge Dataset.
counts.duplicate_attempts counts confirmed HTTP Attempt records whose response
contains at least one verified duplicate; it does not count duplicate items.
Attempt.duplicate is true only after such a CONFIRMED response. Other states
use false because no confirmed duplicate has been observed. Packet response
duplicate_count instead counts duplicate item decisions in that response.
Cancellation
preserves ACCEPTED, unsent becomes NOT_SENT, uncertain sent becomes UNKNOWN.
COMPLETED implies all accepted, COMPLETED_WITH_REJECTIONS includes rejections;
FAILED/CANCELLED/RECOVERY_REQUIRED remain explicit. Historical mode and real
time mode are explicit. Comparison uses dataset/generator/packet/connection/
threads/timing/environment/build; changing both TLS and signature is marked
combined_change. Missing observations use null plus reason.

Packet has exactly run_id/packet_id/request_id/records. Each record has exactly
payment_id/payload_b64/signature_b64. RFC4648 standard padded encoding is
checked by decode-and-reencode; payload <=4096 bytes, signature <=1MiB,
HTTP body <=16MiB, packet <=100 records. Bank verifies the received original
bytes, then parses all bytes and compares registered context/frozen records.
The signature message excludes implementation_id; Run config still binds it.

Run context is registered internally: run_id/dataset_id/dataset_digest/payer_id,
algorithm_id/parameter_set_id/key_id/public_key_ref/public_key_format/
public_key_digest/tls_profile_id/session_auth_ref/allowed_records.
allowed_records list payment_id/record_digest pairs. It contains no private
key or credential values. Profiles, public key and run cannot be introduced
by an untrusted packet. Trusted gateway context is internal only, with source
restriction and credential checks before accepting nginx metadata.

`verify_packet(packet, trusted_gateway_context, registered_run_context) ->
VerifiedPacket` returns run_id/packet_id/request_id/instructions/rejections/
gateway_context; each rejection is payment_id/reason_code. `VerifiedInstruction`
holds run_id/dataset_id/dataset_digest/payment/payload_digest/key_id/algorithm_id/
parameter_set_id/tls_profile_id. It is a sealed, immutable in-process value,
not an HTTP input DTO. Only P05 verification can mint it. P06 tests use a
separate explicitly named test factory; production imports no test factory.
`accept_verified(VerifiedInstruction) -> AcceptanceResult` inserts the unique
(run_id,payment_id), returning the original result for a verified duplicate.
AcceptanceResult is a single decision: schema_version/run_id/item. The auxiliary
packet_result adds packet_id/request_id, items and accepted/rejected/duplicate
counts for a P07 HTTP packet response. The P05 verification_result instead has
valid/reason_code/payload_digest decisions and verified/rejected counts; it
does not assign a business ACCEPTED state. VerifiedPacket is strictly internal
and is not serialized as the public bank response.
Different signed bytes for the same payload are permitted; changed content
conflicts. Invalid later attempts never overwrite an ACCEPTED result.

P05 implements verification and fixture RunContext without a business DB;
P06 implements Dataset/RunContext/acceptance persistence; P07 connects the
same verification pipeline. No direct-success demonstration path is retained.
Control responses retain the actual FastSoy wrapper and normalize to snake_case
at one boundary; bank responses preserve raw HTTP 403/413/422/409 and per-item
decisions at 200. Paths and endpoint owners are in control-api-map.json.

Formal record fields are fixed as follows; exact primitive types, required
members, bounds and closed references reside in schema.json. Additional
properties are rejected, and null is never an alternative spelling of absent.

- Dataset: schema_version/dataset_id/state/generator_version/seed/currency/items/
  dataset_digest/created_at. generator_version is a versioned business generator,
  not an executable reference; timestamps are RFC3339 with timezone.
- RunConfig: schema_version/run_id/dataset_id/dataset_digest/generator_version/
  algorithm/tls_profile_id/tls_profile/packet_size/concurrency/threads/
  connection_policy/connect_timeout_s/packet_timeout_s/run_timeout_s/timing_policy.
  algorithm is the triple, and tls_profile.id must equal tls_profile_id.
- RunEvent: schema_version/run_id/seq/event_type/state/elapsed_ms/occurred_at/
  payment_id/packet_id/item_result/reason_code. seq is monotonic per Run;
  elapsed_ms is a nonnegative observation or null before measurement.
- RunResult: schema_version/run_id/state/mode/config/counts/items/attempts/timings/
  accepted_throughput/throughput_reason_code/acceptance_curve/environment_digest/
  build_ids/combined_change/error. Throughput is accepted unique instructions/s;
  curve points are elapsed_ms/unique_accepted, never sent or duplicate counts.
- RunContext: schema_version/run_id/dataset_id/dataset_digest/payer_id/algorithm_id/
  parameter_set_id/key_id/public_key_ref/public_key_format/public_key_digest/
  tls_profile_id/session_auth_ref/allowed_records. Each allowed record is
  payment_id/record_digest. No credential or private key bytes are present.
- TLS Profile: schema_version/id/tls_version/http_version/expected_group/
  cipher_policy/ca_ref/server_name/endpoint_ref/expected_cert_public_key_type/
  verify_peer/verify_hostname/early_data/session_resumption/connection_policy/
  source_build_evidence. tls_version="1.3", http_version="1.1", server_name=
  "localhost", cipher_policy="TLS_AES_128_GCM_SHA256" and certificate public
  type="ECDSA P-256". The two ids map only to X25519 and X25519MLKEM768.
  source_build_evidence contains source_commits (openssl/liboqs/oqs_provider/
  curl/nginx), build_id, artifact_sha256 (openssl/curl/nginx), evidence_ref and
  evidence_sha256. References are server tokens, never arbitrary URLs or paths.
  This public provenance schema is not proof that a future bank Profile works.

The baseline is enforced at these owners:

| Baseline | Contract and next implementation owner |
| --- | --- |
| B01 paths | .plan/repo-map.json; every Plan uses registered scopes |
| B02 algorithm identity | manifests/capabilities/selection; P03 and P04 binaries |
| B03 TLS identity | tls_profile/gateway_context; P05 trusted gateway |
| B04 Dataset | payment/dataset + canonical digest; P06 immutable persistence |
| B05 bytes | canonical_encoding.py and independent goldens; P03 C reuse |
| B06 trust | controlled_ref/run_context/sealed values; P05/P06 credentials |
| B07 native ABI | crypto_task/crypto_result/native_event; P03/P04 adapters |
| B08 states | counts/items/attempts/transitions; P06/P07 persistence |
| B09 HTTP | boundary adapters/API map; P05/P07 raw bank router |
| B10 timing | explicit ns/ms and null reasons; P03/P07 measured observations |
| B11 display | mode/config/environment/build snapshots; P08 comparisons |

The required frozen contract digest is separate from runtime capability data.
P03/P04 update actual registration/build reports without silently editing
these shapes. A later shape or byte change must be versioned and invalidate
affected downstream acceptance evidence through the existing source snapshots.
