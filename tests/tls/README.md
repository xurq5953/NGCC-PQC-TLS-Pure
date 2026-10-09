# P05 TLS acceptance gates

Run the required gates from the repository root in the frozen Ubuntu-24.04
WSL environment. The runner uses the P01-managed `uv`, framework project and
virtual environment in offline, no-sync mode. It never installs dependencies
or starts or stops services; the P05 owner controls the Nginx and bank service
lifecycle.

```sh
.runtime/tools/just --justfile tests/tls/Justfile gate P05-G01
.runtime/tools/just --justfile tests/tls/Justfile gate P05-G02
.runtime/tools/just --justfile tests/tls/Justfile gate P05-G03
.runtime/tools/just --justfile tests/tls/Justfile gate P05-G04
.runtime/tools/just --justfile tests/tls/Justfile gate P05-G05
.runtime/tools/just --justfile tests/tls/Justfile gate P05-G06
```

`all` runs those six gates serially. Each gate emits one JSON record containing
its gate ID, measured assertion count, `skipped: 0`, failures, and process
status. A gate with no executed assertions cannot pass.

G01 and G06 submit fresh signed packets through `transport.run_packet`, the
locked OQS curl client, Nginx, and the raw bank verification route. G02 makes
real OQS curl attempts with an unrelated CA bundle, the wrong hostname, and a
TLS group unsupported by the selected listener. G03 checks overwritten
external evidence headers, missing credentials, direct upstream access, and
a synthetic non-loopback ASGI source. G04 sends amount, signature, unknown-key,
and cross-Run negative packets through the real TLS listener and bank route.
G05 is limited to the transport's documented failure-classifier and response
parser boundaries; it does not assert a result from a network request.

All gate-created packets, curl response files, registered test contexts,
public transport evidence, and native verification journals remain under the
private P05 Linux runtime. Gate output contains assertion labels and safe
status codes only. Network evidence uses the request's own Nginx event; the
runner does not use `openssl s_client` or a separate TLS preflight as payment
evidence.
