# P10 static Nginx compatibility proposal

This is a preparation-only replacement for `deploy/phase1/web.conf.template`.
The locked Nginx build at `scripts/bootstrap/crypto/build.sh:308-320` passes
`--without-http_rewrite_module`; the current template uses `return`, `if`, and
regex locations, all of which depend on that missing module and/or PCRE.
No P01/P05 binary or prior scope changes are proposed.

The minimal integration is confined to P10 asset/config rendering:

1. Keep `@NGINX_ROOT@` and `@DIST_ROOT@` bound to the selected instance and the
   already prepared `p10-assets/dist` tree.
2. Replace the current `@ICONIFY_MAP@` expansion with `@ICONIFY_LOCATIONS@`:
   emit exactly nine `location = /iconify/<fixed-prefix>.json` blocks, each
   using a quoted absolute `alias` to that profile's already hash-verified
   `iconify/<fixed-prefix>.json`, `default_type application/json`, and the
   existing cache header. Prefix locations deny all other Iconify requests.
   Reject config-render paths containing Nginx-meaningful quote, dollar,
   semicolon, brace, CR, or LF characters.
3. Before writing the config, enumerate the frozen dist tree without following
   symlinks and fail closed if it contains any restricted suffix from the old
   rule (`.map`, `.pem`, `.key`, `.sqlite`, `.sqlite3`, `.db`, `.log`, `.conf`,
   `.sh`, `.py`, `.toml`). The dist tree's manifest digest must still match.
   This keeps forbidden files out of the served tree without regex locations.
4. Preserve the same-origin `/api/` proxy to `127.0.0.1:20999`, the fixed
   127.0.0.1:19528 listener, the private per-profile Nginx root, and SPA
   history fallback via core `try_files`. Use `deny all` for explicit
   sensitive prefixes; do not use `return`, `if`, regex locations, or rewrite.
5. Retire only the exact old rendered config after validating its owner,
   canonical path, and digest under the existing profile lifecycle lock; then
   render the new config and let the existing lifecycle `nginx -t` gate decide
   whether startup can proceed. Never edit the frozen TLS gateway config.

The template and these rendering constraints have not been run through the
locked Nginx binary. This is a proposed P10-only repair, not an Nginx or P10
PASS claim.
