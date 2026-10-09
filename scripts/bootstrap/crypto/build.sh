#!/usr/bin/env bash
set -Eeuo pipefail

# Native, project-local build for the P01 cryptography/TLS dependencies.
# Sources are exported from the frozen Git commits; no upstream source is edited.

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
repo_root="$(cd -- "$script_dir/../../.." && pwd -P)"
lock_file="$repo_root/.plan/environment.lock.json"
crypto_root="$repo_root/.runtime/crypto"
prefix="$crypto_root/install"
libdir="$prefix/lib"
bindir="$prefix/bin"
logs="$crypto_root/logs"
runtime_build_root="$(jq -er '.runtime_build_root // .runtime_data_root' "$lock_file")"
build_root="$runtime_build_root/build-crypto"
source_root="$build_root/sources"
builds="$build_root/build"
jobs=4

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

need() {
  command -v "$1" >/dev/null 2>&1 || die "required command not found: $1"
}

for tool in git tar sha256sum jq cmake ninja make gcc perl ldd awk cut date find grep head sort tee tr xargs curl realpath stat; do
  need "$tool"
done

[[ "$(uname -m)" == "x86_64" ]] || die "P01 crypto build requires x86_64 Linux; found $(uname -m)"
[[ -d "$repo_root/.git" ]] || die "not a Git worktree: $repo_root"
[[ -f "$lock_file" ]] || die "missing environment lock: $lock_file"
project_id="$(jq -er '.project_id' "$lock_file")"
expected_build_root="/home/xurq/.cache/ngcc-pqfin/$project_id"
[[ "$runtime_build_root" == "$expected_build_root" ]] || die "runtime_build_root must be the project-owned persistent scratch path $expected_build_root"
[[ -d "$runtime_build_root" ]] || die "the locked persistent scratch root must exist before build: $runtime_build_root"
[[ ! -L "$runtime_build_root" ]] || die "runtime_build_root must not be a symlink"
[[ "$(realpath -- "$runtime_build_root")" == "$expected_build_root" ]] || die "runtime_build_root realpath differs from its locked project path"
[[ "$(stat -c '%U:%a' "$runtime_build_root")" == "xurq:700" ]] || die "runtime_build_root must be owned by xurq with mode 0700"
[[ "$(id -un)" == "xurq" ]] || die "the locked WSL build must run as xurq"
[[ ! -L "$build_root" && ! -L "$source_root" && ! -L "$builds" ]] || die "project build subdirectories must not be symlinks"
mkdir -p "$build_root"
[[ "$(realpath -- "$build_root")" == "$expected_build_root/build-crypto" ]] || die "build root escaped the project-owned persistent scratch"

mkdir -p "$source_root" "$builds" "$logs" "$libdir/ossl-modules"
[[ "$(realpath -- "$source_root")" == "$build_root/sources" ]] || die "source export root escaped the project-owned scratch"
[[ "$(realpath -- "$builds")" == "$build_root/build" ]] || die "component build root escaped the project-owned scratch"

safe_remove_tree() {
  local target="$1" parent="$2" target_real parent_real
  [[ ! -L "$target" ]] || die "refusing to recursively remove symlink: $target"
  parent_real="$(realpath -- "$parent")"
  target_real="$(realpath -m -- "$target")"
  [[ "$target_real" == "$parent_real"/* ]] || die "refusing to remove path outside expected scratch parent: $target_real"
  rm -rf -- "$target"
}

locked_commit() {
  jq -er --arg id "$1" '.dependencies[] | select(.id == $id) | .commit' "$lock_file"
}

locked_archive_sha() {
  jq -er --arg id "$1" '.dependencies[] | select(.id == $id) | .source_archive_sha256' "$lock_file"
}

export_source() {
  local name="$1"
  local source="$repo_root/.runtime/upstream/$name"
  local destination="$source_root/$name"
  local commit expected_sha actual_commit actual_sha
  commit="$(locked_commit "$name")"
  expected_sha="$(locked_archive_sha "$name")"
  [[ -d "$source/.git" ]] || die "locked upstream Git checkout missing: $source"
  actual_commit="$(git -C "$source" rev-parse "$commit^{commit}")"
  [[ "$actual_commit" == "$commit" ]] || die "$name commit does not resolve to lock"
  actual_sha="$(git -c core.autocrlf=false -c core.eol=lf -C "$source" archive --format=tar "$commit" | sha256sum | cut -d' ' -f1)"
  [[ "$actual_sha" == "$expected_sha" ]] || die "$name archive digest mismatch: expected $expected_sha got $actual_sha"
  if [[ "$name" == "oqs-demos" ]]; then
    printf '%s %s %s (verified for reference only; archive not extracted)\n' "$name" "$commit" "$actual_sha"
    return 0
  fi
  mkdir -p "$destination"
  git -c core.autocrlf=false -c core.eol=lf -C "$source" archive --format=tar "$commit" | tar -xf - -C "$destination"
  printf '%s %s %s\n' "$name" "$commit" "$actual_sha"
}

printf 'Repo root: %s\nBuild root: %s\nInstall prefix: %s\nJobs: %s\n' \
  "$repo_root" "$build_root" "$prefix" "$jobs"
printf 'Exporting only the commits and archive digests in %s\n' "$lock_file"
for name in openssl liboqs oqs-provider curl nginx oqs-demos; do
  export_source "$name"
done | tee "$logs/source-export.log"

openssl_src="$source_root/openssl"
liboqs_src="$source_root/liboqs"
provider_src="$source_root/oqs-provider"
provider_git_src="$repo_root/.runtime/upstream/oqs-provider"
curl_src="$source_root/curl"
nginx_src="$source_root/nginx"

uv_tag="$(jq -er '.dependencies[] | select(.id == "uv") | .tag' "$lock_file")"
uv_asset="$(jq -er '.dependencies[] | select(.id == "uv") | .asset' "$lock_file")"
uv_asset_sha="$(jq -er '.dependencies[] | select(.id == "uv") | .asset_sha256' "$lock_file")"
python_version="$(jq -er '.dependencies[] | select(.id == "python") | .version' "$lock_file")"
uv_tools="$build_root/tools"
uv_archive="$uv_tools/$uv_asset"
uv_dir="$uv_tools/uv-x86_64-unknown-linux-gnu"
uv_bin="$uv_dir/uv"
mkdir -p "$uv_tools"
[[ "$(realpath -- "$uv_tools")" == "$build_root/tools" ]] || die "uv tool directory escaped the project-owned scratch"
[[ ! -L "$uv_archive" && ! -L "$uv_dir" ]] || die "locked uv paths must not be symlinks"
if [[ ! -f "$uv_archive" ]] || [[ "$(sha256sum "$uv_archive" | cut -d' ' -f1)" != "$uv_asset_sha" ]]; then
  rm -f "$uv_archive"
  curl --fail --location --retry 3 \
    "https://github.com/astral-sh/uv/releases/download/$uv_tag/$uv_asset" \
    --output "$uv_archive" 2>&1 | tee "$logs/download-uv.log"
fi
actual_uv_sha="$(sha256sum "$uv_archive" | cut -d' ' -f1)"
[[ "$actual_uv_sha" == "$uv_asset_sha" ]] || die "locked uv asset digest mismatch: expected $uv_asset_sha got $actual_uv_sha"
actual_uv_version=""
if [[ -x "$uv_bin" ]]; then
  actual_uv_version="$("$uv_bin" --version 2>/dev/null | awk 'NR == 1 { print $2; exit }')"
fi
if [[ ! -x "$uv_bin" ]] || [[ "$actual_uv_version" != "$uv_tag" ]]; then
  safe_remove_tree "$uv_dir" "$uv_tools"
  tar -xzf "$uv_archive" -C "$uv_tools"
fi
[[ -x "$uv_bin" ]] || die "locked uv asset did not contain $uv_bin"
actual_uv_version="$("$uv_bin" --version | awk 'NR == 1 { print $2; exit }')"
[[ "$actual_uv_version" == "$uv_tag" ]] || die "uv binary version differs from locked $uv_tag: found $actual_uv_version"

printf '\n== Verify or build isolated OpenSSL ==\n'
openssl_tag="$(jq -er '.dependencies[] | select(.id == "openssl") | .tag' "$lock_file")"
openssl_expected_version="${openssl_tag#openssl-}"
openssl_build_action="built-from-locked-source"
if [[ -x "$bindir/openssl" && -f "$libdir/libssl.so.3" && -f "$libdir/libcrypto.so.3" ]]; then
  if "$bindir/openssl" version -a > "$logs/reused-openssl-version.log" 2>&1 \
    && ldd "$bindir/openssl" > "$logs/reused-openssl.ldd.txt" \
    && grep -F "OpenSSL $openssl_expected_version " "$logs/reused-openssl-version.log" >/dev/null \
    && grep -F "OPENSSLDIR: \"$prefix/ssl\"" "$logs/reused-openssl-version.log" >/dev/null \
    && grep -F "MODULESDIR: \"$libdir/ossl-modules\"" "$logs/reused-openssl-version.log" >/dev/null \
    && grep -F "$libdir/libssl.so.3" "$logs/reused-openssl.ldd.txt" >/dev/null \
    && grep -F "$libdir/libcrypto.so.3" "$logs/reused-openssl.ldd.txt" >/dev/null; then
    openssl_build_action="verified-existing-install-reused"
  fi
fi
if [[ "$openssl_build_action" == "built-from-locked-source" ]]; then
  (
    cd "$openssl_src"
    LDFLAGS="-Wl,-rpath,$libdir" ./Configure linux-x86_64 shared \
      --prefix="$prefix" --openssldir="$prefix/ssl" --libdir=lib
    make -j"$jobs"
    make install_sw install_ssldirs
  ) 2>&1 | tee "$logs/build-openssl.log"
else
  printf 'Reusing verified OpenSSL %s from %s\n' "$openssl_expected_version" "$prefix" | tee "$logs/build-openssl.log"
fi
[[ -x "$bindir/openssl" ]] || die "OpenSSL install did not create $bindir/openssl"
"$bindir/openssl" version -a > "$logs/verified-openssl-version.log" 2>&1
grep -F "OpenSSL $openssl_expected_version " "$logs/verified-openssl-version.log" >/dev/null || die "isolated OpenSSL version does not match locked $openssl_expected_version"
grep -F "OPENSSLDIR: \"$prefix/ssl\"" "$logs/verified-openssl-version.log" >/dev/null || die "isolated OpenSSL configuration directory differs from the project prefix"
ldd "$bindir/openssl" > "$logs/verified-openssl.ldd.txt"
grep -F "$libdir/libssl.so.3" "$logs/verified-openssl.ldd.txt" >/dev/null || die "OpenSSL executable does not resolve private libssl"
grep -F "$libdir/libcrypto.so.3" "$logs/verified-openssl.ldd.txt" >/dev/null || die "OpenSSL executable does not resolve private libcrypto"

printf '\n== Build liboqs against the isolated OpenSSL ==\n'
cmake -S "$liboqs_src" -B "$builds/liboqs" -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="$prefix" \
  -DCMAKE_INSTALL_LIBDIR=lib \
  -DCMAKE_INSTALL_RPATH="$libdir" \
  -DCMAKE_PREFIX_PATH="$prefix" \
  -DOPENSSL_ROOT_DIR="$prefix" \
  -DOQS_USE_OPENSSL=ON \
  -DBUILD_SHARED_LIBS=ON \
  -DOQS_BUILD_ONLY_LIB=ON \
  -DOQS_DIST_BUILD=ON \
  '-DOQS_MINIMAL_BUILD=SIG_ml_dsa_65;KEM_ml_kem_768' 2>&1 | tee "$logs/configure-liboqs.log"
liboqs_cache="$builds/liboqs/CMakeCache.txt"
grep -Fx 'OQS_DIST_BUILD:BOOL=ON' "$liboqs_cache" >/dev/null || die "liboqs CMake cache does not confirm OQS_DIST_BUILD=ON"
grep -F 'OQS_MINIMAL_BUILD:' "$liboqs_cache" | grep -F 'SIG_ml_dsa_65;KEM_ml_kem_768' >/dev/null || die "liboqs CMake cache does not confirm the frozen minimal algorithm set"
grep -Fx 'OQS_USE_OPENSSL:BOOL=ON' "$liboqs_cache" >/dev/null || die "liboqs CMake cache does not confirm OpenSSL RNG integration"
grep -F "OPENSSL_ROOT_DIR:" "$liboqs_cache" | grep -F "=$prefix" >/dev/null || die "liboqs CMake cache did not select the isolated OpenSSL prefix"
grep -E '^(OQS_DIST_BUILD|OQS_MINIMAL_BUILD|OQS_USE_OPENSSL|OPENSSL_ROOT_DIR|CMAKE_INSTALL_PREFIX|BUILD_SHARED_LIBS):' "$liboqs_cache" > "$crypto_root/liboqs-build-config.txt"
cmake --build "$builds/liboqs" --parallel "$jobs" 2>&1 | tee "$logs/build-liboqs.log"
cmake --install "$builds/liboqs" 2>&1 | tee "$logs/install-liboqs.log"
oqs_config_header="$prefix/include/oqs/oqsconfig.h"
grep -Fx '#define OQS_ENABLE_SIG_ml_dsa_65 1' "$oqs_config_header" >/dev/null || die "installed liboqs omitted ML-DSA-65"
grep -Fx '#define OQS_ENABLE_KEM_ml_kem_768 1' "$oqs_config_header" >/dev/null || die "installed liboqs omitted ML-KEM-768"
unexpected_algorithms="$(awk '/^#define OQS_ENABLE_(SIG|KEM)_/ && $3 == "1" && $2 !~ /^(OQS_ENABLE_SIG_ML_DSA|OQS_ENABLE_KEM_ML_KEM|OQS_ENABLE_SIG_ml_dsa_65(_x86_64)?|OQS_ENABLE_KEM_ml_kem_768(_x86_64)?)$/ { print $2 }' "$oqs_config_header")"
[[ -z "$unexpected_algorithms" ]] || die "installed liboqs enables algorithms outside the frozen set: $unexpected_algorithms"

printf '\n== Build and install oqs-provider ==\n'
provider_minimal_src="$source_root/oqs-provider-minimal"
provider_registry_evidence="$crypto_root/provider-registry"
[[ "$provider_minimal_src" == "$source_root/oqs-provider-minimal" ]] || die "unexpected provider scratch source path"
safe_remove_tree "$provider_minimal_src" "$source_root"
[[ ! -L "$provider_registry_evidence" ]] || die "provider registry evidence path must not be a symlink"
mkdir -p "$provider_registry_evidence"
[[ "$(realpath -- "$provider_registry_evidence")" == "$crypto_root/provider-registry" ]] || die "provider evidence path escaped the project workspace"
cp -a "$provider_src" "$provider_minimal_src"
provider_commit="$(locked_commit oqs-provider)"
provider_archive_sha="$(locked_archive_sha oqs-provider)"
UV_CACHE_DIR="$build_root/uv-cache" \
  "$uv_bin" run --no-project --managed-python --python "$python_version" \
  --with-requirements "$provider_minimal_src/oqs-template/requirements.txt" -- \
  python "$script_dir/prepare_provider.py" \
    "$provider_minimal_src" "$provider_git_src" "$liboqs_src" "$provider_registry_evidence" \
    --provider-archive-sha256 "$provider_archive_sha" \
    --provider-commit "$provider_commit" \
    --python-version "$python_version" 2>&1 | tee "$logs/prepare-oqs-provider-registry.log"
locked_provider_patch_sha="$(jq -er '.dependencies[] | select(.id == "oqs-provider") | .patch_sha256' "$lock_file")"
locked_provider_generator="$(jq -c '.dependencies[] | select(.id == "oqs-provider") | .generator' "$lock_file")"
provider_generation_json="$(cat "$provider_registry_evidence/provider-registry-generation.json")"
provider_inputs_json="$(cat "$provider_registry_evidence/provider-generator-inputs.json")"
actual_provider_patch_sha="$(sha256sum "$provider_registry_evidence/provider-registry.patch" | cut -d' ' -f1)"
empty_patch_sha="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
[[ "$locked_provider_patch_sha" != "$empty_patch_sha" ]] || die "oqs-provider registry patch is not registered in the environment lock"
[[ "$actual_provider_patch_sha" == "$locked_provider_patch_sha" ]] || die "generated oqs-provider patch SHA differs from environment lock"
[[ "$(jq -r '.generate_yml_before_sha256' "$provider_registry_evidence/provider-generator-inputs.json")" == "$(jq -r '.input_sha256' <<< "$locked_provider_generator")" ]] || die "provider generator input YAML SHA differs from environment lock"
[[ "$(jq -r '.generate_yml_after_sha256' "$provider_registry_evidence/provider-registry-generation.json")" == "$(jq -r '.selected_input_sha256' <<< "$locked_provider_generator")" ]] || die "selected provider generator input SHA differs from environment lock"
[[ "$(jq -r '.python_version' <<< "$locked_provider_generator")" == "$(jq -r '.python_version_lock' <<< "$provider_generation_json")" ]] || die "provider generator Python version differs from environment lock"
[[ "$(jq -cS '.python_packages' <<< "$locked_provider_generator")" == "$(jq -cS '.python_packages' <<< "$provider_generation_json")" ]] || die "provider generator Python package versions differ from environment lock"
[[ "$(jq -cS '.selected_registry' <<< "$locked_provider_generator")" == "$(jq -cS '.selected_registry' <<< "$provider_generation_json")" ]] || die "provider generator selection differs from environment lock"
[[ "$(jq -c '.changed_files' <<< "$locked_provider_generator")" == "$(jq -c '.changed_files' <<< "$provider_generation_json")" ]] || die "provider generator changed-file list differs from environment lock"
[[ "$(jq -cS '.generated_file_sha256' <<< "$locked_provider_generator")" == "$(jq -cS '.generated_file_sha256' <<< "$provider_generation_json")" ]] || die "provider generator output manifest differs from environment lock"
[[ "$(jq -r '.path' <<< "$locked_provider_generator")" == "$(jq -r '.generator.path' <<< "$provider_inputs_json")" ]] || die "provider generator path differs from environment lock"
cmake -S "$provider_minimal_src" -B "$builds/oqs-provider-minimal" -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_PREFIX_PATH="$prefix" \
  -DOPENSSL_ROOT_DIR="$prefix" \
  -DOPENSSL_MODULES_PATH="$libdir/ossl-modules" \
  -DCMAKE_INSTALL_PREFIX="$prefix" \
  -DCMAKE_INSTALL_LIBDIR=lib \
  -DCMAKE_BUILD_RPATH="$libdir" \
  -DCMAKE_INSTALL_RPATH="$libdir" 2>&1 | tee "$logs/configure-oqs-provider.log"
cmake --build "$builds/oqs-provider-minimal" --target oqsprovider --parallel "$jobs" 2>&1 | tee "$logs/build-oqs-provider.log"
cmake --install "$builds/oqs-provider-minimal" 2>&1 | tee "$logs/install-oqs-provider.log"

[[ -f "$libdir/ossl-modules/oqsprovider.so" ]] || die "oqsprovider module was not installed"

cat > "$prefix/ssl/oqs-provider.cnf" <<'EOF'
openssl_conf = openssl_init

[openssl_init]
providers = provider_sect

[provider_sect]
default = default_sect
oqsprovider = oqsprovider_sect

[default_sect]
activate = 1

[oqsprovider_sect]
activate = 1
EOF

export OPENSSL_MODULES="$libdir/ossl-modules"
export OPENSSL_CONF="$prefix/ssl/oqs-provider.cnf"

printf '\n== Verify the custom OpenSSL and load oqsprovider ==\n'
"$bindir/openssl" version -a 2>&1 | tee "$logs/openssl-version.log"
"$bindir/openssl" list -providers -provider default -provider oqsprovider -verbose 2>&1 | tee "$logs/providers.log"
awk '
  /^  oqsprovider$/ { in_provider = 1; next }
  in_provider && /^  [[:alnum:]_-]+$/ { exit }
  in_provider && /status: active/ { active = 1 }
  END { if (!active) exit 1 }
' "$logs/providers.log" || die "OpenSSL did not report oqsprovider identifier as active"

printf '\n== Build curl with CMake and the isolated OpenSSL ==\n'
cmake -S "$curl_src" -B "$builds/curl" -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="$prefix" \
  -DCMAKE_INSTALL_RPATH="$libdir" \
  -DCMAKE_PREFIX_PATH="$prefix" \
  -DOPENSSL_ROOT_DIR="$prefix" \
  -DOPENSSL_USE_STATIC_LIBS=FALSE \
  -DCURL_USE_OPENSSL=ON \
  -DCURL_USE_PKGCONFIG=OFF \
  -DBUILD_CURL_EXE=ON \
  -DBUILD_SHARED_LIBS=ON \
  -DBUILD_STATIC_LIBS=OFF \
  -DBUILD_TESTING=OFF \
  -DBUILD_EXAMPLES=OFF \
  -DHTTP_ONLY=ON \
  -DUSE_NGHTTP2=OFF \
  -DUSE_LIBIDN2=OFF \
  -DCURL_USE_LIBPSL=OFF \
  -DCURL_USE_LIBSSH2=OFF \
  -DCURL_USE_LIBSSH=OFF 2>&1 | tee "$logs/configure-curl.log"
if ! grep -F "$prefix/lib/libssl.so" "$builds/curl/CMakeCache.txt" >/dev/null; then
  grep -E 'OPENSSL_(CRYPTO|SSL)_LIBRARY|OPENSSL_INCLUDE_DIR' "$builds/curl/CMakeCache.txt" | tee "$logs/curl-openssl-selection.log"
  grep -F "$prefix/lib" "$logs/curl-openssl-selection.log" >/dev/null || die "curl CMake did not select project-local OpenSSL"
fi
cmake --build "$builds/curl" --parallel "$jobs" 2>&1 | tee "$logs/build-curl.log"
cmake --install "$builds/curl" 2>&1 | tee "$logs/install-curl.log"

printf '\n== Build nginx with the same isolated OpenSSL ==\n'
nginx_prefix="$prefix/nginx"
(
  cd "$nginx_src"
  ./auto/configure \
    --prefix="$nginx_prefix" \
    --sbin-path="$nginx_prefix/sbin/nginx" \
    --modules-path="$nginx_prefix/modules" \
    --conf-path="$nginx_prefix/conf/nginx.conf" \
    --pid-path="$nginx_prefix/run/nginx.pid" \
    --error-log-path="$nginx_prefix/logs/error.log" \
    --http-log-path="$nginx_prefix/logs/access.log" \
    --with-http_ssl_module \
    --without-http_rewrite_module \
    --without-http_gzip_module \
    --with-cc-opt="-I$prefix/include" \
    --with-ld-opt="-L$libdir -Wl,-rpath,$libdir -Wl,-rpath-link,$libdir"
  make -j"$jobs"
  make install
) 2>&1 | tee "$logs/build-nginx.log"

printf '\n== Build the real liboqs ML-DSA-65 C example ==\n'
mkdir -p "$crypto_root/examples"
gcc -std=c11 -O2 -Wall -Wextra -Werror \
  -I"$prefix/include" \
  "$script_dir/example_signature.c" \
  -L"$libdir" -Wl,-rpath,"$libdir" -loqs -lcrypto \
  -o "$crypto_root/examples/oqs-signature-example" 2>&1 | tee "$logs/build-signature-example.log"
"$crypto_root/examples/oqs-signature-example" 2>&1 | tee "$logs/signature-example.log"
grep -q '"verify":"PASS"' "$logs/signature-example.log" || die "real liboqs signature example failed"

printf '\n== Record dynamic linkage and build metadata ==\n'
mkdir -p "$crypto_root/linkage"
ldd "$bindir/openssl" > "$crypto_root/linkage/openssl.ldd.txt"
ldd "$libdir/liboqs.so" > "$crypto_root/linkage/liboqs.ldd.txt"
ldd "$libdir/ossl-modules/oqsprovider.so" > "$crypto_root/linkage/oqsprovider.ldd.txt"
ldd "$bindir/curl" > "$crypto_root/linkage/curl.ldd.txt"
ldd "$nginx_prefix/sbin/nginx" > "$crypto_root/linkage/nginx.ldd.txt"
ldd "$crypto_root/examples/oqs-signature-example" > "$crypto_root/linkage/oqs-signature-example.ldd.txt"
for linkage_file in "$crypto_root"/linkage/*.ldd.txt; do
  if [[ "$linkage_file" == *curl.ldd.txt || "$linkage_file" == *nginx.ldd.txt || "$linkage_file" == *openssl.ldd.txt ]]; then
    grep -F "$libdir/libssl.so.3" "$linkage_file" >/dev/null || die "expected private libssl resolution missing in $linkage_file"
    grep -F "$libdir/libcrypto.so.3" "$linkage_file" >/dev/null || die "expected private libcrypto resolution missing in $linkage_file"
  fi
done
grep -F "$libdir/libcrypto.so.3" "$crypto_root/linkage/liboqs.ldd.txt" >/dev/null || die "liboqs is not linked to project-local OpenSSL"

"$bindir/openssl" list -tls-groups > "$logs/tls-groups.log" 2>&1
grep -F 'X25519' "$logs/tls-groups.log" >/dev/null || die "isolated OpenSSL is missing classical X25519 group support"
grep -F 'X25519MLKEM768' "$logs/tls-groups.log" >/dev/null || die "isolated OpenSSL is missing X25519MLKEM768 group support"

"$bindir/curl" --version 2>&1 | tee "$logs/curl-version.log"
grep -F 'OpenSSL/3.5.9' "$logs/curl-version.log" >/dev/null || die "curl did not report project OpenSSL 3.5.9"
"$nginx_prefix/sbin/nginx" -V 2>&1 | tee "$logs/nginx-version.log"

artifact_hashes="$(sha256sum \
  "$bindir/openssl" "$libdir/libcrypto.so.3" "$libdir/libssl.so.3" \
  "$libdir/liboqs.so" "$libdir/ossl-modules/oqsprovider.so" \
  "$bindir/curl" "$nginx_prefix/sbin/nginx" \
  "$crypto_root/examples/oqs-signature-example" \
  "$prefix/ssl/oqs-provider.cnf" | awk '{print $2" "$1}' | jq -Rn '[inputs | split(" ") | {(.[0]): .[1]}] | add')"
linkage_reports="$(find "$crypto_root/linkage" -maxdepth 1 -type f -name '*.ldd.txt' -print0 | sort -z | xargs -0 sha256sum | awk '{print $2" "$1}' | jq -Rn '[inputs | split(" ") | {(.[0]): .[1]}] | add')"
locked_sources="$(jq -c '[.dependencies[] | select(.id == "openssl" or .id == "liboqs" or .id == "oqs-provider" or .id == "curl" or .id == "nginx" or .id == "oqs-demos") | {id, url, tag, commit, source_archive_sha256, patch_sha256, license_files}]' "$lock_file")"
provider_registry="$(jq -n -c --argjson generated "$(cat "$provider_registry_evidence/provider-registry-generation.json")" \
  --arg locked_patch_sha "$locked_provider_patch_sha" \
  --arg inputs_sha "$(sha256sum "$provider_registry_evidence/provider-generator-inputs.json" | cut -d' ' -f1)" \
  --arg patch_sha "$(sha256sum "$provider_registry_evidence/provider-registry.patch" | cut -d' ' -f1)" \
  '{generator_inputs_sha256: $inputs_sha, generation: $generated, patch_sha256: $patch_sha, locked_patch_sha256: $locked_patch_sha}')"
for json_input_name in provider_registry locked_sources artifact_hashes linkage_reports; do
  json_input_value="${!json_input_name}"
  jq -e . >/dev/null <<< "$json_input_value" || die "final build report input is not valid JSON: $json_input_name"
done

provider_version="$(awk '/^  oqsprovider$/ { in_provider = 1; next } in_provider && /version:/ { print $2; exit }' "$logs/providers.log")"
[[ "$provider_version" == "0.11.0" ]] || die "unexpected active oqsprovider version: $provider_version"
liboqs_version="$(jq -r '.liboqs_version' "$logs/signature-example.log")"
[[ "$liboqs_version" == "0.16.0" ]] || die "unexpected loaded liboqs version: $liboqs_version"

jq -n \
  --arg project_id "$(jq -r '.project_id' "$lock_file")" \
  --arg generated_at_utc "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --arg repo_root "$repo_root" \
  --arg build_root "$build_root" \
  --arg install_prefix "$prefix" \
  --arg cmake_version "$(cmake --version | head -n1)" \
  --arg gcc_version "$(gcc --version | head -n1)" \
  --arg uv_version "$("$uv_bin" --version | head -n1)" \
  --arg python_version "$python_version" \
  --arg openssl_version "$(head -n1 "$logs/openssl-version.log")" \
  --arg openssl_build_action "$openssl_build_action" \
  --arg curl_version "$(head -n1 "$logs/curl-version.log")" \
  --arg nginx_version "$(head -n1 "$logs/nginx-version.log")" \
  --arg provider_version "$provider_version" \
  --arg liboqs_version "$liboqs_version" \
  --arg liboqs_build_config_sha256 "$(sha256sum "$crypto_root/liboqs-build-config.txt" | cut -d' ' -f1)" \
  --arg provider_path "$libdir/ossl-modules/oqsprovider.so" \
  --arg oqs_library_path "$libdir/liboqs.so" \
  --argjson provider_registry "$provider_registry" \
  --argjson sources "$locked_sources" \
  --argjson artifact_hashes "$artifact_hashes" \
  --argjson linkage_reports "$linkage_reports" \
  --rawfile provider_load "$logs/providers.log" \
  --rawfile signature_example "$logs/signature-example.log" \
  --rawfile openssl_tls_groups "$logs/tls-groups.log" \
  --rawfile openssl_ldd "$crypto_root/linkage/openssl.ldd.txt" \
  --rawfile liboqs_ldd "$crypto_root/linkage/liboqs.ldd.txt" \
  --rawfile provider_ldd "$crypto_root/linkage/oqsprovider.ldd.txt" \
  --rawfile curl_ldd "$crypto_root/linkage/curl.ldd.txt" \
  --rawfile nginx_ldd "$crypto_root/linkage/nginx.ldd.txt" \
  --rawfile example_ldd "$crypto_root/linkage/oqs-signature-example.ldd.txt" \
  '{
    schema_version: 1,
    project_id: $project_id,
    generated_at_utc: $generated_at_utc,
    runtime: {kind: "wsl", architecture: "x86_64", repo_root: $repo_root, build_root: $build_root},
    toolchain: {cmake: $cmake_version, gcc: $gcc_version, uv: $uv_version, python: $python_version, jobs: 4},
    source_selection: $sources,
    build: {
      install_prefix: $install_prefix,
      openssl: {version: $openssl_version, install_action: $openssl_build_action, config: ($install_prefix + "/ssl/oqs-provider.cnf"), modules_dir: ($install_prefix + "/lib/ossl-modules")},
      liboqs: {version: $liboqs_version, path: $oqs_library_path, minimal_build: ["SIG_ml_dsa_65", "KEM_ml_kem_768"], dist_build: true, cmake_config: ($repo_root + "/.runtime/crypto/liboqs-build-config.txt"), cmake_config_sha256: $liboqs_build_config_sha256, rng: "liboqs OQS_USE_OPENSSL with project-local OpenSSL RAND_bytes; no fixed seed"},
      oqs_provider: {version: $provider_version, path: $provider_path, load_verified: ($provider_load | contains("oqsprovider") and contains("status: active")), generated_registry: $provider_registry},
      curl: {version: $curl_version, path: ($install_prefix + "/bin/curl"), openssl_backend: "project-local OpenSSL 3.5.9 via shared libraries", cmake_build: true},
      nginx: {version: $nginx_version, path: ($install_prefix + "/nginx/sbin/nginx"), openssl_backend: "project-local OpenSSL 3.5.9 via shared libraries"},
      signature_example: {path: ($repo_root + "/.runtime/crypto/examples/oqs-signature-example"), result: ($signature_example | fromjson), algorithm: "ML-DSA-65"},
      openssl_tls_groups: ($openssl_tls_groups | split("\n") | map(select(length > 0)))
    },
    artifact_sha256: $artifact_hashes,
    linkage_report_sha256: $linkage_reports,
    linkage_reports: {
      openssl: $openssl_ldd,
      liboqs: $liboqs_ldd,
      oqs_provider: $provider_ldd,
      curl: $curl_ldd,
      nginx: $nginx_ldd,
      signature_example: $example_ldd
    },
    linkage_report_paths: [
      ($repo_root + "/.runtime/crypto/linkage/openssl.ldd.txt"),
      ($repo_root + "/.runtime/crypto/linkage/liboqs.ldd.txt"),
      ($repo_root + "/.runtime/crypto/linkage/oqsprovider.ldd.txt"),
      ($repo_root + "/.runtime/crypto/linkage/curl.ldd.txt"),
      ($repo_root + "/.runtime/crypto/linkage/nginx.ldd.txt"),
      ($repo_root + "/.runtime/crypto/linkage/oqs-signature-example.ldd.txt")
    ],
    tls_service_started: false,
    secrets_generated_or_logged: false
  }' > "$crypto_root/build-report.json.tmp"
mv "$crypto_root/build-report.json.tmp" "$crypto_root/build-report.json"

printf 'Build report: %s\n' "$crypto_root/build-report.json"
printf 'OpenSSL groups: %s\n' "$(grep -E 'X25519|MLKEM' "$logs/tls-groups.log" | tr '\n' ' ')"
printf 'Native signature example: %s\n' "$(cat "$logs/signature-example.log")"
printf 'curl linkage: %s\n' "$(grep -E 'lib(ssl|crypto)\.so' "$crypto_root/linkage/curl.ldd.txt" | tr '\n' ' ')"
printf 'nginx linkage: %s\n' "$(grep -E 'lib(ssl|crypto)\.so' "$crypto_root/linkage/nginx.ldd.txt" | tr '\n' ' ')"
