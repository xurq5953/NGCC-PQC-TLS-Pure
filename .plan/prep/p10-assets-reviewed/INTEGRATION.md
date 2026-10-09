# P10 release assets (reviewed preparation copy)

This is a preparation-only module for eventual placement at
`deploy/phase1/assets.py`. It does not run as written in this workspace and no
build or runtime operation was performed for this copy.

## Frozen inputs and reuse

`prepare()` requires `.plan/evidence/P08.json` to exist, identify this project,
and report formal `P08` status `PASS`. It recomputes the exact P08
`source_snapshot` using the repository's read-only route snapshot tool and
requires the recorded snapshot to equal the current source. The manifest
retains both that complete snapshot and the evidence-file digest. This prep
workspace currently has no `.plan/evidence/P08.json`, so preparation will
fail closed until root produces current P08 evidence.

The build-input object also binds the web source tree copied to the P08 private
stage, the P08 and P10-relevant frontend build settings, the root Justfile, the
frontend lockfile, the complete environment-lock digest, and the actual locked
Just, Node, and pnpm executable hashes. The lockfile hash must also match the
value in the frozen environment lock. `prepare()` compares the private staged
source with the repository input before using it. A later source, tool, lock,
environment, evidence, or build-setting change makes the published bundle
unusable until a separately reviewed build is made.

An existing `p10-assets` tree is reused only if its exact top-level layout,
manifest inputs, dist/Iconify hashes, build-log hash, and nine allowed
Iconify collection names all match. A mismatch raises a fixed error; the code
does not overwrite or erase an existing release.

## Build and publication boundary

The explicit preparation path uses the existing locked
`just build frontend` recipe in the P08 private project copy. It clears ambient
`VITE_*` and Node/npm overrides before setting the fixed same-origin API,
static Iconify origin, storage prefix, and base URL. It does not install
packages or download collections. The selected Iconify JSON files are
extracted from the already staged `@iconify/json` package.

Each build gets one random, direct child staging directory under the frozen
private runtime. The source `web/dist` tree is copied through no-follow checks;
any root or nested symlink and any special file is rejected. Manifest and
output hashes are checked before a Linux `RENAME_NOREPLACE` publishes the
directory atomically as `p10-assets`. Concurrent preparation can reuse only
the winning bundle after independently checking every current input and
output. A failed run preserves `build.log` in a private diagnostic file and
removes only its own canonical staging directory after validating the captured
device/inode, owner, mode, entry types, links, and device boundaries. Cleanup
fails closed if any staging entry no longer meets that policy.

The static Nginx document root remains the published `dist` child. Build logs,
manifest, icons, sources, dependencies, DB files, credentials, TLS material,
and native private material are outside that document root. The manifest keeps
`offline_from_scratch_compilation` as `NOT_VERIFIED`; using a prepared local
toolchain does not prove an offline-from-zero compilation.

## Integration and verification boundary

`instance_config()` continues to use the fixed lifecycle `InstanceConfig`
contract without passing a `dist_root` constructor argument. It validates the
current P08 snapshot and asset digests before allowing the manager to build
profile Nginx settings. The manager must call `prepare()` only as an explicit
preparation action, never during normal startup; normal startup only validates
the already-published tree.

No tests, static parser, build, network, service, browser, or database action
was run for this draft. This document is not P10 evidence and makes no PASS
claim.
