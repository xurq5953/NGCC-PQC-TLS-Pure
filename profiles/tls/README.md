# P05 private TLS gateway

The package exposes the two frozen TLS profiles and a local Nginx gateway for
the P05 bank endpoints. `resolve_profile()` returns a validated P02
`tls_profile`; `endpoint_url()` accepts only `verify-packet` and `packets` and
always maps to localhost ports 20443 or 21443.

The gateway uses the P01-owned CA, server certificate, and server key directly
from the private `tls-base` directory. It verifies certificate copies against
the P01 evidence digests and never copies, prints, or returns the private key.
`ca_certificate_file()` returns only the owned CA path after the same digest and
mode checks. `certificate_metadata()` reports separate DER and PEM SHA-256
fingerprints and does not claim a measured TLS CertificateVerify algorithm.

Call `init()` (or `uv run python -m profiles.tls.gateway init`) to create independent
0600 client Authorization and gateway token files plus the private Nginx
configuration. Initialization validates the locked Nginx binary and config;
it does not start the service. The root bank boundary receives only the
explicit request-header allowlist, checks source and both credentials, strips
the credentials, then records trusted TLS context. Authorization, internal
tokens, request bodies, and query strings are excluded from the access log.

`credential_files()` returns paths, never credential values. Give curl the
client header file with its `-H @<path>` syntax. The independent internal token
file is for the root-owned bank boundary only. Do not copy either file into the
repository or include their contents in logs or evidence.

`start()`, `stop()`, and `status()` manage only the process matching the private
P05 PID record, frozen project-local Nginx binary, config path, start time,
process group, and session. Importing this package has no service side effects.
The gateway listens only on `127.0.0.1`, uses TLS 1.3 / HTTP/1.1 /
`TLS_AES_128_GCM_SHA256`, constrains each port to its registered group, disables
session resumption, tickets, early data, and keepalive, and proxies only the two
fixed bank paths to `127.0.0.1:20999`.

The frozen Nginx has no PCRE or rewrite module. Its group map uses the
case-insensitive literal keys `X25519`, `0x001D`, `X25519MLKEM768` and
`0x11EC`; every other scalar remains unverified. Operate the independent
bank and gateway with `just --justfile deploy/pqfin-tls/Justfile
init|start|stop|status` in the bound Linux checkout. These commands retain
the existing P01 services and databases.

`read_access_event(request_id)` accepts only a 32-character lowercase Nginx
request ID, waits at most two seconds, requires exactly one complete JSON line,
validates actual `$ssl_curve` and upstream UUID correlation, and returns the
parsed event, original raw line (including its newline), and SHA-256 of those
exact line bytes. Empty upstream IDs are allowed only on non-success events.

This package supplies the gateway layer only. The root-owned ASGI boundary and
the real signed-packet end-to-end gates remain the authority for identity and
P05 acceptance; code presence alone is not a PASS result.
