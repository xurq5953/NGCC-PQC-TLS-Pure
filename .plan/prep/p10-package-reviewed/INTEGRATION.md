# P10 package allowlist preparation

This is a preparation note for the future P10 G06 source/runtime allowlists. The draft now has an explicit `materialize(root=ROOT)` API that, if promoted and deliberately invoked, copies only fixed hash-checked runtime files and the missing PQMagic license, then writes fixed source/runtime manifests. It does not create a release archive or verify the package. The API is bound to this repository and refuses to proceed unless P08 and P09 each have current positive PASS evidence. No materialization was run for this preparation, and there is still no P10 claim or acceptance result.

The future provenance member must match the G06 author's sanitized schema exactly and be generated synthetically as `provenance/environment-lock-summary.json`. It records the frozen lock digest and a canonical digest of the native hash map. It must not archive `.plan/environment.lock.json` or its WSL/user/cache/data paths. The declared boundary is `BOUND_UBUNTU_24_04_WSL`, `portable_to_new_machine: false`, and `offline_from_scratch_compilation: NOT_VERIFIED`.

## Source allowlist scope

The draft keeps fixed, reviewed source roots for the application, versioned contracts, P10 release implementation, TLS and crypto configuration/build recipes, migrations, project native code and registrations, the native C test sources used by the build, TLS profiles, approved bootstrap scripts, shared tools/contracts, frontend source/packages/public assets, and the worker. The frontend build directly imports `web/src/assets/imgs/soybean.jpg`; that exact MIT asset is included. The frontend's Oxfmt/Oxlint/ESLint/editor configuration is also included so the source snapshot retains its build/check inputs. Fixed source roots include `Justfile` alongside `CMakeLists.txt` and `Makefile`, so the P10 entry recipes and any scoped native/bootstrap recipes are not dropped by suffix filtering.

The following direct source files close known runtime/build entrypoints that would otherwise be absent from the directory allowlist:

- `Plan/tools/route_plan.py` and its required `Plan/plan_index.json` data.
- `run.py`, `uv.toml`, root README files, and the frozen Python/frontend manifests and lockfiles.
- `tests/ui/pqc/runtime.py`, `tests/ui/pqc/browser_fonts.py`, and their three package initializers. The P10 asset preparation path imports `runtime`; the offline browser path imports `browser_fonts`. This ships the helper code only. It does not include browser binaries, system fonts, font bytes, test reports, or private staging data.
- `tools/contracts/**`, `contracts/v1/**`, and the native source/registration/schema/parameter/build files are retained by their fixed source roots.

The allowlist intentionally does not walk `.plan`, `.runtime`, `node_modules`, private staging, uploads, logs, build caches, databases, certificates, keys, browser/font caches, or OS font directories. P10's seven generated operational/support documents are added separately by G06. Files with code identifiers such as `token` or `secret` are not rejected on their names; scanning is for actual secret values and private material.

## Runtime copy and digest rules

Every runtime row is a copied regular file under `deploy/phase1/public-runtime/`. `materialize()` reads only fixed private sources, verifies their pinned/current digests, writes absent public targets with exclusive creation, and reuses existing targets only if they are single-link regular files with identical bytes. It never overwrites a target, does not follow the `liboqs.so` link, and rolls back only files and empty directories created during a failed invocation. Its lock key is `.runtime/crypto/install/lib/liboqs.so`, but its canonical input is the regular `liboqs.so.0.16.0` target whose SHA matches the lock. The API was not run here.

| Private source and digest source | Fixed public target | License record | Expected evidence |
|---|---|---|---|
| `.runtime/crypto/install/bin/openssl` — frozen environment-lock hash `e492228bf5ad9762064422b31b25102b03792421229e17b588c759807bbfb13c` | `deploy/phase1/public-runtime/crypto/bin/openssl` | `deploy/pqfin-base/licenses/openssl-LICENSE.txt` | OpenSSL 3.5.9 |
| `.runtime/crypto/install/lib/libcrypto.so.3` — frozen hash `153ce4d2ba0e0d712148848efd4691a69172689c32e7379a7cbacebf2a9023df` | `deploy/phase1/public-runtime/crypto/lib/libcrypto.so.3` | `deploy/pqfin-base/licenses/openssl-LICENSE.txt` | OpenSSL 3.5.9 |
| `.runtime/crypto/install/lib/libssl.so.3` — frozen hash `06016d77b18a399f2cf9957ffe44e76e822605bdb8d925b1fe79387304ee056b` | `deploy/phase1/public-runtime/crypto/lib/libssl.so.3` | `deploy/pqfin-base/licenses/openssl-LICENSE.txt` | OpenSSL 3.5.9 |
| Canonical `.runtime/crypto/install/lib/liboqs.so.0.16.0` — frozen lock key `.runtime/crypto/install/lib/liboqs.so`, hash `e9c6a39f21d2203426e727ecdc24355870145a9c4215237b0ce3befc9064e1e8` | `deploy/phase1/public-runtime/crypto/lib/liboqs.so` | `deploy/pqfin-base/licenses/liboqs-LICENSE.txt` | liboqs 0.16.0 and its required notices |
| `.runtime/crypto/install/lib/ossl-modules/oqsprovider.so` — frozen hash `a2b558cd55847889c1610fc59b46528100eb6f27a12fe75c8dbb1b3321b4ef3d` | `deploy/phase1/public-runtime/crypto/lib/ossl-modules/oqsprovider.so` | `deploy/pqfin-base/licenses/oqs-provider-LICENSE.txt` | oqs-provider 0.11.0 |
| `.runtime/crypto/install/bin/curl` — frozen hash `d7c0d494c14001d3a406a3fe7d7c0c5e67f1b4633b8d07771f7c6eb533a5dcb9` | `deploy/phase1/public-runtime/crypto/bin/curl` | `deploy/pqfin-base/licenses/curl-COPYING` | curl 8.14.0-DEV |
| `.runtime/crypto/install/nginx/sbin/nginx` — frozen hash `acae865bebed6fa6caf0883a5a2c2ede70cf65cb8667f9482fa308d7f66ee243` | `deploy/phase1/public-runtime/crypto/sbin/nginx` | `deploy/pqfin-base/licenses/nginx-LICENSE` | Nginx 1.28.3 |
| `${runtime_build_root}/native/pqfin-native` — exact digest read from private `native/build-provenance.json` and checked against the staged target | `deploy/phase1/public-runtime/native/bin/pqfin-native` | root `LICENSE` | P03 evidence plus `NativeRunner` build/source verification |
| `${runtime_build_root}/native/pqfin-aigis-native` — private build manifest digest must equal formal P04-G01 SHA `c0edf656f4b745c6f024cedd2a1401239ce61e62ff25c14f447f56096a54a2b1` | `deploy/phase1/public-runtime/native/bin/pqfin-aigis-native` | `deploy/phase1/licenses/pqmagic-LICENSE.txt` (the project `LICENSE` is also included) | P04-G01 at `b10bb0b46e1a`; upstream PQMagic commit `b9ea5ce134966b8f90d637bab97178a92ae130f3` |
| `${runtime_build_root}/native/pqfin-kem-native` — exact digest read from private `native/build-provenance.json` and checked against the staged target | `deploy/phase1/public-runtime/native/bin/pqfin-kem-native` | root `LICENSE` | P04 evidence plus `NativeRunner` build/source verification |

For all three project executables, the map is fixed to `native/core/launcher.py`'s executable names and `native/core/build.py`'s `native/` release build. The generator requires P03 and P04 six-gate positive PASS evidence, the private manifest's release (`sanitize: OFF`) digest map, and the actual public-runtime file to match each digest. It checks the Aigis hash against the digest-addressed P04-G01 raw evidence. The private `build-provenance.json` and its source map are never archived. The build manifest is not a P01 hash pin; baseline and KEM hashes are dynamically verified against that manifest and their staged targets. The P10 G01/G06 route and offline-package checks still need to establish currentness and final package integrity.

`deploy/phase1/licenses/pqmagic-LICENSE.txt` is the fixed release-scoped destination for the native Aigis license; this avoids changing the already-frozen P01 license scope. The materializer verifies the exact private upstream `LICENSE` SHA-256 `8e5ff532fec98583b82c0c6e720dc4c706795f338d4cefffb0c322cce998958c` before creating that copy. This task did not create or copy it.

The P01 lock also names an OQS provider configuration and a signature example, but the latter is not a required runtime service binary. The config is not copied directly because it may bind private absolute paths; P10 should use its reviewed release template and include/hash that template if required by the fixed runtime. No CA or server private key, certificate, signing key, database, actor, test Dataset/Run, or user data is a package input.

## Runtime prerequisites and limits

Locked `uv`, `just`, Node, and pnpm are preparation/build tools; Python 3.12.15 and Redis 7.2.16 are runtime prerequisites in the existing bound WSL installation. They are not mapped as package binaries in this draft. Their versions and upstream licenses are listed in the source/provenance materials, but a fully self-contained runtime archive has not been demonstrated. P10 must state the exact offline runtime prerequisites and verify the real isolated-network lifecycle before describing the demo as offline-capable.

The static `dist` and nine allowlisted Iconify collection trees come from the fixed P10 asset stage and are archived separately from the source/runtime allowlists. `iconify_license_provenance(root)` reads each staged collection's actual `info` metadata, verifies the nine fixed prefixes against the asset manifest and locked `@iconify/json` 2.2.472 package, and returns source-declared license/author/project URL fields plus collection, info, license-record, tree, manifest, and lock digests. `iconify_license_provenance_bytes(root)` produces canonical JSON bytes for the synthetic `provenance/iconify-license-provenance.json` tar member. It does not infer individual licenses from the npm package's top-level license. The function was not run here, and only G06's checks against the actual staged metadata can establish attribution completeness.

G06 should archive `native-binary` rows with executable mode `0755` (or restore that mode during safe extraction); ordinary JSON/license/source members may use `0644`. The generator sets copied binary file modes from the verified private source, but the tar writer/extractor must preserve executability for the native programs to launch.

The package remains bound to this Ubuntu 24.04 WSL environment. The native binaries contain platform-specific build paths/RPATH assumptions, and runtime configuration uses fixed private roots. No new-machine portability, offline dependency installation, offline-from-zero compilation, new CPU compatibility, or portable TLS private material is established by this preparation.

## Not performed

No runtime/build files were copied, no public-runtime target was created, and no generator, tests, builds, service, database, browser, or network action was run. The materializer and provenance APIs remain unexecuted prep code pending root integration and review. This note and the adjacent Python draft are not P10 evidence, a package inventory, or an acceptance result.
