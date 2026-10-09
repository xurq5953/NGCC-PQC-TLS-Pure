# P10 source-closure review: private TLS runtime inputs

This prep copy starts from the current `deploy/phase1/package_material.py`. Its sole code change is adding `("deploy/pqfin-tls", "LICENSE")` to `SOURCE_ROOTS`. It is not a production edit, package inventory, gate result, or P10 acceptance.

## Missing direct dependency

The allowlist currently walks `deploy/phase1` and `deploy/pqfin-base/tls`, but the running worker and TLS gateway use a different root:

- `worker/pqc/runtime.py:18` dynamically loads `deploy/pqfin-tls/bank_runtime.py` by fixed path. The worker runtime therefore needs that file in the source archive.
- `profiles/tls/gateway.py:33` reads `deploy/pqfin-tls/nginx.conf.template`. The profile's Nginx configuration is rendered from that template, so the file is a runtime source dependency.
- `deploy/pqfin-tls/Justfile` and `run.sh` are in the same fixed directory and are admitted by the existing `Justfile` basename and `.sh` suffix rules.

The minimal generator root entry is:

```python
("deploy/pqfin-tls", "LICENSE"),
```

G06's `_G06_SOURCE_ROOTS` should add the matching string `"deploy/pqfin-tls",` beside `"deploy/phase1",`. Keep the package-material and gate root tuples synchronized. In the explicit required-file checks, require both `deploy/pqfin-tls/bank_runtime.py` and `deploy/pqfin-tls/nginx.conf.template`; add the same exact files to `_G06_SOURCE_FILES`. The root walk admits `.py`, `.template`, `.sh`, and `Justfile`, while these explicit checks prevent a future suffix or basename edit from silently reopening the omission. `deploy/pqfin-tls` currently has no separate license file, so its entries use the existing project `LICENSE` mapping.

No other missing dynamic runtime file dependency was found in the focused review of `worker/pqc/runtime.py` and `profiles/tls/gateway.py`; the other fixed inputs referenced there are already under the included `worker`, `profiles/tls`, or `deploy/phase1` roots.

## Static files and avatars

`app/core/config.py:26` sets the default static root to the repository's `static/`, and `app/__init__.py:179` mounts that directory at `/static`. The workspace currently contains `static/avatars/06edddc5c7db4b7da83beefbf39786dc.jpg`; it is untracked. I did not open or hash its contents. No backend source references that file or requires it as a default avatar, so treat `static/avatars` as possible uploaded/user material and leave it outside the source/runtime allowlists.

The source-owned frontend fallback image is `web/src/assets/imgs/soybean.jpg`, already a fixed source file. `web/src/components/custom/soybean-avatar.vue` imports it; the global header avatar component renders the user's name with an icon rather than reading an application static image. The P10 profile config selects an isolated per-profile static directory, so package setup should create that directory empty. Do not copy repository `static/avatars` into either profile.

## Environment files and reproducible frontend inputs

The current frontend command is `vite build --mode prod` (`web/package.json:30`). Vite loads mode-specific `.env` files from the frontend working directory (`web/vite.config.ts:6`). The asset preparer stages the web tree while excluding only `.env.local` files, then `deploy/phase1/assets.py:386-404` removes inherited `VITE_*` values and injects fixed values from `_BUILD_SETTINGS`: API base `/api/v1`, Vite base `/`, HTTP proxy `N`, same-origin Iconify at `http://127.0.0.1:19528/iconify`, and storage prefix `SOY_P10_`.

Do not add `.env`, `.env.prod`, `.env.test`, `.env.local`, root `.env`, or other active environment files to source/runtime allowlists. This review checked their names/existence only and did not read their contents. Keep actual configuration and secrets outside the archive. The fixed build behavior is represented by `deploy/phase1/assets.py` (already under a source root), `web/vite.config.ts`, the frontend build sources, and the digest-bound asset manifest; G06 archives the built `dist`, Iconify tree, and manifest separately. If a future source rebuild needs an additional non-secret Vite value, add it to a reviewed fixed setting/provenance projection and pass it explicitly; do not rely on or package an active `.env` file.

One separate source-secret review item remains: `app/core/config.py:27` defines a 64-hex `SECRET_KEY` default with a type annotation. The file is in the `app` source root, while the current literal-assignment scan pattern may not recognize the annotated form. This prep does not classify or alter that existing value; G06/root should decide whether this framework default is permitted in the source archive or needs an approved placeholder projection. P10's isolated runtime still requires its per-profile generated secret and must not use a source default as its live secret.

## Scope and non-actions

The only source-code delta in this prep copy is the `deploy/pqfin-tls` root entry. The review did not inspect the untracked avatar bytes or any `.env` contents, and did not modify production metadata, source files, gate files, or upstream Plan inputs. No tests, builds, database access, services, or network operations were run.
