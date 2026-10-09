# P05 packet transport

`run_packet(registered_profile_id, payload_file, registered_run_context, *, operation="verify-packet")`
submits one packet through the locally registered OQS curl and TLS gateway.
The payload must already be an owned, mode `0600`, single-link regular file
under the frozen Linux project runtime. The registered RunContext is checked
against the packet, each signed payload, and the frozen allowed-record digests
before curl starts. Input is capped at the P02 16 MiB HTTP body limit.

Only `tls-classical-v1` and `tls-hybrid-v1` are accepted. The destination,
OQS curl binary, CA file, operation paths, TLS 1.3 group and cipher are selected
from the frozen P01/P05 registry. The curl argv starts with `-q`, uses HTTP/1.1,
checks the CA and `localhost` name, disables proxies and redirect following,
and has a 10 second connect timeout and 120 second request timeout. A fresh
curl process handles each packet; curl retry, insecure mode, extra caller
headers, and caller URLs are not available.

The body, response headers, curl write-out record, and stderr use separate
`0600` files in a random `0700` per-call directory under the private runtime.
The directory is removed after the process has exited and its outputs have
been parsed. A bounded `0600` JSON evidence record is atomically retained in
the private runtime's `evidence/` directory. It contains packet/run/request
identities, request and response body hashes, validated raw curl statistics,
the trusted Nginx access line and its hash when available, public certificate
facts, and the observed TLS timing basis. It never stores request or response
bodies, credentials, stderr, or private paths. Evidence references expose
only the controlled file name and SHA-256. The native journal controlled
reference is an identifier only; transport evidence does not claim that the
bank verified or accepted a payment.

Authorization is provided only through the private header file; credential
contents and curl stderr are never returned or logged.

`PacketCall` is an immutable internal observation with `CONFIRMED`,
`TRANSPORT_FAILED`, or `UNKNOWN` outcome. `CONFIRMED` means a complete HTTP
response and its matching Nginx access event were parsed and correlated; a
valid HTTP 200 response may contain `valid: false` decisions. A complete 403
or 409 contract error is also confirmed as a response and carries its public
error code. A timeout or incomplete response after a possible send stays
`UNKNOWN`; a failure proven to precede HTTP submission is
`TRANSPORT_FAILED`. No outcome means business acceptance.

Successful results are checked against the P02 response schema, Run/packet/
request UUIDs, payment IDs, payload SHA-256 values, cardinality, and per-item
decision counts. The separate 32-hex Nginx request ID must select exactly one
trusted access event with the expected TLS 1.3 group/cipher, a fresh single
request connection, no resumption or early data, and matching upstream UUIDs.
Persistent records keep `request_id` as the packet UUID and carry the separate
32-hex `nginx_request_id`. Error responses may have no UUIDs in the trusted
access line; their evidence still records expected packet identities and
marks that packet-to-access identity correlation incomplete. That state does
not assert bank verification.

Curl `time_appconnect` and `time_connect` are cumulative observations. When the
fresh direct connection and trusted access event are complete,
`tls_phase_observed_ms` is `(time_appconnect - time_connect) * 1000`. This
observed phase includes the TLS handshake and must not be described as KEM
compute time. Missing curl values remain null with a reason in `timings`.

`tests/tls/test_transport.py` exercises strict local parsers and identity
checks only. It does not start the gateway or establish the P05 network gates;
the root P05 owner performs those gates serially.
