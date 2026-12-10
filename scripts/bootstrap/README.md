# Bound P01 runtime

The commands below reproduce the standalone P01 bootstrap checks. For the TLS
workbench, see the [WSL deployment guide](../../docs/wsl-native.md).

Run these commands in the Ubuntu-24.04 repository root recorded by
`.plan/repo_binding.local.json`. The local binding is not a portable source path.
The project uses its own tools and OpenSSL; it does not replace system packages.

```bash
# Explicit installation/build phase; network is allowed here.
bash scripts/bootstrap/framework/install.sh
bash scripts/bootstrap/crypto/build.sh
.runtime/tools/just --justfile scripts/bootstrap/framework/Justfile db-init
python3 -B scripts/bootstrap/tls_base.py init

# Already-installed framework commands use uv internally.
.runtime/tools/just --justfile scripts/bootstrap/framework/Justfile selftest
python3 -B scripts/bootstrap/tls_base.py smoke

# Read-only navigation; verification does not install dependencies.
python3 -B tools/planctl.py status
python3 -B tools/planctl.py verify P01

# Stop only identified project processes.
.runtime/tools/just --justfile scripts/bootstrap/framework/Justfile stop
python3 -B scripts/bootstrap/tls_base.py stop
```

Framework: `http://127.0.0.1:19527/login`, backend
`http://127.0.0.1:19999/health`, isolated Redis `127.0.0.1:16379`.
P01 TLS precheck: `https://localhost:18443/health.txt` (X25519),
`https://localhost:19443/health.txt` (X25519MLKEM768). Both use the same ECDSA
test chain and require the private runtime CA. These static TLS endpoints
prove the TLS base; P05 supplies the payment verification path.

Private configuration, SQLite database, tokens and certificate private keys
stay below the bound Linux `runtime_data_root`, with directories 0700 and
files 0600. Runtime/build caches are ignored. Public certificates and fixed
source/asset/license digests are retained in the P01 evidence and environment
lock. Service commands refuse occupied ports or mismatched PID identities.

`verify` runs the six registered required gates. A single `--case P01-Gxx`
does not write complete Plan evidence. Missing gates, empty/skipped checks,
invalid Git HEAD, changing sources, timeout, excessive output or secret
output prevent PASS. Complete gate reports are saved per invocation; changing
service status later does not overwrite previous execution evidence.

The independent PQMagic source is a pinned candidate. P04 must verify and
register its actual ABI/capabilities before the product can select it.
