# Project-local native cryptography toolchain

`scripts/bootstrap/crypto/build.sh` exports the commits and canonical Git archive
digests in `.plan/environment.lock.json`, then builds them in the bound Ubuntu
WSL runtime. Run it from Windows with:

```powershell
wsl.exe -d Ubuntu-24.04 -- bash /mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS/scripts/bootstrap/crypto/build.sh
```

The script uses four build workers and installs only under
`.runtime/crypto/install`. OpenSSL is built first; liboqs, oqs-provider, curl,
and nginx then use that dedicated OpenSSL prefix. It does not call apt, replace
system OpenSSL, change any upstream source, or start a service. The CMake curl
build and Nginx configure flags are local adaptations of the locked
`oqs-demos` curl/Nginx container recipes. Compression and rewrite modules are
disabled to avoid an unrelated PCRE dependency; Nginx HTTP proxy and TLS remain
available.

After a successful build, source `deploy/pqfin-base/crypto/env.sh` in WSL to
select the project binaries, library path, provider module directory, and
OpenSSL provider configuration. Build logs, linkage reports, hashes, and the
real liboqs signature example are written below ignored `.runtime/crypto/`.
The example uses liboqs' default OpenSSL `RAND_bytes` source with no fixed seed,
creates key material only in process memory, checks ML-DSA-65 sign/verify, and
cleanses its private key before exit.
