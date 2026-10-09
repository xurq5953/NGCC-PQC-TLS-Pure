#!/usr/bin/env bash
set -Eeuo pipefail
source "$(dirname "$0")/common.sh"

ARCHIVE_DIR="$TOOLS_DIR/cache"
mkdir -p "$ARCHIVE_DIR" "$TOOLS_DIR/uv-cache" "$TOOLS_DIR/npm-cache"
chmod 700 "$ARCHIVE_DIR" "$TOOLS_DIR/uv-cache" "$TOOLS_DIR/npm-cache"

[[ "$(uname -m)" == "x86_64" ]] || fail "the locked Linux tool assets require x86_64"

UV_SHA="$(uv_asset_sha)"
JUST_SHA="$(just_asset_sha)"
UV_TAR="$ARCHIVE_DIR/uv-0.12.22-x86_64-unknown-linux-gnu.tar.gz"
JUST_TAR="$ARCHIVE_DIR/just-1.58.0-x86_64-unknown-linux-musl.tar.gz"

download() {
    local url="$1"
    local destination="$2"
    curl --silent --show-error --proto '=https' --tlsv1.2 --fail --location --retry 3 \
        --output "$destination" "$url"
}

safe_remove_tool_tree() {
    local target="$1"
    local tool_root tool_target current component
    case "$target" in
        "$TOOLS_DIR"/*) ;;
        *) fail "refusing to remove a path outside .runtime/tools: $target" ;;
    esac
    tool_root="$(realpath "$TOOLS_DIR")"
    current="$TOOLS_DIR"
    IFS='/' read -r -a remove_parts <<< "${target#"$TOOLS_DIR"/}"
    for component in "${remove_parts[@]}"; do
        [[ -n "$component" ]] || continue
        current="$current/$component"
        [[ ! -L "$current" ]] || fail "refusing to recursively remove a path containing a symlink: $current"
    done
    tool_target="$(realpath -m "$target")"
    case "$tool_target" in
        "$tool_root"/*) ;;
        *) fail "refusing to remove a path outside .runtime/tools: $target" ;;
    esac
    [[ "$tool_target" != "$tool_root" ]] || fail "refusing to remove the tools root"
    rm -rf -- "$tool_target"
}

download "https://github.com/astral-sh/uv/releases/download/0.12.22/uv-x86_64-unknown-linux-gnu.tar.gz" "$UV_TAR"
printf '%s  %s\n' "$UV_SHA" "$UV_TAR" | sha256sum --check --status || fail "uv release archive SHA-256 mismatch"
UV_EXTRACT="$(mktemp -d "$ARCHIVE_DIR/uv.XXXXXX")"
    tar -xzf "$UV_TAR" -C "$UV_EXTRACT"
UV_BIN="$(find "$UV_EXTRACT" -type f -name uv -print -quit)"
[[ -n "$UV_BIN" ]] || fail "uv binary was not present in the verified archive"
install -m 0755 "$UV_BIN" "$TOOLS_UV"
    safe_remove_tool_tree "$UV_EXTRACT"
[[ "$("$TOOLS_UV" --version | awk '{print $2}')" == "0.12.22" ]] || fail "installed uv version did not match 0.12.22"

download "https://github.com/casey/just/releases/download/1.58.0/just-1.58.0-x86_64-unknown-linux-musl.tar.gz" "$JUST_TAR"
printf '%s  %s\n' "$JUST_SHA" "$JUST_TAR" | sha256sum --check --status || fail "just release archive SHA-256 mismatch"
JUST_EXTRACT="$(mktemp -d "$ARCHIVE_DIR/just.XXXXXX")"
tar -xzf "$JUST_TAR" -C "$JUST_EXTRACT"
JUST_BIN="$(find "$JUST_EXTRACT" -type f -name just -print -quit)"
[[ -n "$JUST_BIN" ]] || fail "just binary was not present in the verified archive"
install -m 0755 "$JUST_BIN" "$TOOLS_JUST"
    safe_remove_tool_tree "$JUST_EXTRACT"
[[ "$("$TOOLS_JUST" --version)" == "just 1.58.0" ]] || fail "installed just version did not match 1.58.0"

NODE_TAG="$(node_tag)"
[[ "$NODE_TAG" == "v$NODE_VERSION" ]] || fail "Node tag in the lock does not match the framework bootstrap pin"
NODE_URL="$(node_asset_url)"
NODE_SHA="$(node_asset_sha)"
NODE_BASE="https://nodejs.org/dist/$NODE_TAG"
NODE_ARCHIVE="$(basename "$NODE_URL")"
NODE_TAR="$ARCHIVE_DIR/$NODE_ARCHIVE"
NODE_SUMS="$ARCHIVE_DIR/SHASUMS256-$NODE_TAG.txt"
download "$NODE_BASE/SHASUMS256.txt" "$NODE_SUMS"
NODE_SUMS_SHA="$(awk -v name="$NODE_ARCHIVE" '$2 == name {print $1; exit}' "$NODE_SUMS")"
[[ "$NODE_SUMS_SHA" == "$NODE_SHA" ]] || fail "locked Node archive SHA-256 differs from official SHASUMS256.txt"
download "$NODE_URL" "$NODE_TAR"
printf '%s  %s\n' "$NODE_SHA" "$NODE_TAR" | sha256sum --check --status || fail "Node archive SHA-256 differs from the environment lock"
printf '%s\n' "$NODE_SHA" > "$WORKSPACE_FRAMEWORK_DIR/node-asset.sha256"
chmod 600 "$WORKSPACE_FRAMEWORK_DIR/node-asset.sha256"
if [[ ! -x "$NODE_HOME/bin/node" ]] || [[ "$("$NODE_HOME/bin/node" --version 2>/dev/null || true)" != "v$NODE_VERSION" ]]; then
    NODE_EXTRACT="$(mktemp -d "$ARCHIVE_DIR/node.XXXXXX")"
    tar -xJf "$NODE_TAR" -C "$NODE_EXTRACT"
    safe_remove_tool_tree "$NODE_HOME"
    mv "$NODE_EXTRACT/node-v$NODE_VERSION-linux-x64" "$NODE_HOME"
    rmdir "$NODE_EXTRACT"
fi
[[ "$("$NODE_HOME/bin/node" --version)" == "v$NODE_VERSION" ]] || fail "installed Node version did not match $NODE_VERSION"

PNPM_URL="$(pnpm_asset_url)"
PNPM_INTEGRITY="$(pnpm_asset_integrity)"
PNPM_TAR="$ARCHIVE_DIR/pnpm-$PNPM_VERSION.tgz"
download "$PNPM_URL" "$PNPM_TAR"
PNPM_ACTUAL_INTEGRITY="sha512-$(openssl dgst -sha512 -binary "$PNPM_TAR" | base64 -w 0)"
[[ "$PNPM_ACTUAL_INTEGRITY" == "$PNPM_INTEGRITY" ]] || fail "pnpm tarball integrity differs from the environment lock"
safe_remove_tool_tree "$PNPM_ROOT"
mkdir -p "$PNPM_ROOT"
PATH="$NODE_HOME/bin:$PATH" \
NPM_CONFIG_CACHE="$TOOLS_DIR/npm-cache" \
NPM_CONFIG_USERCONFIG=/dev/null \
"$NODE_HOME/bin/npm" install --prefix "$PNPM_ROOT" --no-save --ignore-scripts --no-audit --no-fund \
    "$PNPM_TAR" \
    > "$WORKSPACE_FRAMEWORK_DIR/pnpm-tool-install.log" 2>&1 || fail "pnpm package installation failed; see private diagnostic log"
chmod 600 "$WORKSPACE_FRAMEWORK_DIR/pnpm-tool-install.log"
cat > "$TOOLS_PNPM" <<EOF
#!/usr/bin/env bash
set -Eeuo pipefail
TOOLS_DIR="$TOOLS_DIR"
NODE="\$TOOLS_DIR/node-v$NODE_VERSION-linux-x64/bin/node"
PNPM="\$TOOLS_DIR/pnpm-$PNPM_VERSION/node_modules/pnpm/bin/pnpm.mjs"
exec "\$NODE" "\$PNPM" "\$@"
EOF
chmod 0755 "$TOOLS_PNPM"
[[ "$("$TOOLS_PNPM" --version)" == "$PNPM_VERSION" ]] || fail "installed pnpm version did not match $PNPM_VERSION"

UV_LOCK_EXPECTED="$(jq -er '.framework_lockfiles["uv.lock"]' "$ENV_LOCK_FILE")"
PNPM_LOCK_EXPECTED="$(jq -er '.framework_lockfiles["web/pnpm-lock.yaml"]' "$ENV_LOCK_FILE")"
UV_LOCK_BEFORE="$(sha256sum "$REPO_ROOT/uv.lock" | awk '{print $1}')"
PNPM_LOCK_BEFORE="$(sha256sum "$REPO_ROOT/web/pnpm-lock.yaml" | awk '{print $1}')"
[[ "$UV_LOCK_BEFORE" == "$UV_LOCK_EXPECTED" ]] || fail "uv.lock differs from the bound pre-install digest"
[[ "$PNPM_LOCK_BEFORE" == "$PNPM_LOCK_EXPECTED" ]] || fail "web/pnpm-lock.yaml differs from the bound pre-install digest"

INSTALL_LOG="$PRIVATE_LOGS/dependency-install.log"
mkdir -p "$PRIVATE_LOGS"
chmod 700 "$PRIVATE_LOGS"
PYTHON_INSTALL_LOG="$PRIVATE_LOGS/python-install.log"
set +e
(
    export UV_PYTHON_INSTALL_DIR="$PRIVATE_ROOT/python"
    export UV_CACHE_DIR="$TOOLS_DIR/uv-cache"
    export UV_MANAGED_PYTHON=1
    "$TOOLS_UV" --verbose python install --no-bin "$PYTHON_VERSION"
) > "$PYTHON_INSTALL_LOG" 2>&1
PYTHON_INSTALL_RC=$?
set -e
chmod 600 "$PYTHON_INSTALL_LOG"
[[ "$PYTHON_INSTALL_RC" == "0" ]] || fail "private managed CPython install failed; see private python-install.log"
PYTHON_DISTRIBUTION="$(UV_PYTHON_INSTALL_DIR="$PRIVATE_ROOT/python" "$TOOLS_UV" python list --only-installed "$PYTHON_VERSION" | awk 'NR==1 {print; exit}')"
[[ "$PYTHON_DISTRIBUTION" == *"$PRIVATE_ROOT/python"* ]] || fail "uv did not install the locked CPython under runtime_data_root"
PYTHON_BUILD_EXPECTED="$(jq -er '.dependencies[] | select(.id == "python") | .build' "$ENV_LOCK_FILE")"
PYTHON_BINARY_SHA_EXPECTED="$(jq -er '.dependencies[] | select(.id == "python") | .executable_sha256' "$ENV_LOCK_FILE")"
PYTHON_BIN="$(awk 'NR==1 {print $2; exit}' <<< "$PYTHON_DISTRIBUTION")"
[[ "$PYTHON_BIN" == "$PRIVATE_ROOT/python/"* && -x "$PYTHON_BIN" && ! -L "$PYTHON_BIN" ]] || fail "uv managed Python executable is outside the bound private directory or is not a regular executable"
PYTHON_DIST_ROOT="${PYTHON_BIN%/bin/python3.12}"
[[ -f "$PYTHON_DIST_ROOT/BUILD" ]] || fail "uv-managed Python distribution omitted its BUILD identity file"
PYTHON_BUILD_ACTUAL="$(cat "$PYTHON_DIST_ROOT/BUILD")"
[[ "$PYTHON_BUILD_ACTUAL" == "$PYTHON_BUILD_EXPECTED" ]] || fail "uv-managed Python BUILD identity differs from the environment lock"
PYTHON_BINARY_SHA_ACTUAL="$(sha256sum "$PYTHON_BIN" | awk '{print $1}')"
[[ "$PYTHON_BINARY_SHA_ACTUAL" == "$PYTHON_BINARY_SHA_EXPECTED" ]] || fail "uv-managed Python interpreter SHA-256 differs from the environment lock"
set +e
(
    cd "$REPO_ROOT"
    export PATH="$TOOLS_DIR:$NODE_HOME/bin:$PATH"
    export UV_PROJECT_ENVIRONMENT="$RUNTIME_VENV"
    export UV_CACHE_DIR="$TOOLS_DIR/uv-cache"
    export UV_PYTHON_INSTALL_DIR="$PRIVATE_ROOT/python"
    export UV_MANAGED_PYTHON=1
    export UV_PYTHON="$PYTHON_VERSION"
    export UV_FROZEN=1
    "$TOOLS_JUST" install backend
) > "$INSTALL_LOG" 2>&1
BACKEND_RC=$?
if [[ "$BACKEND_RC" == "0" ]]; then
    (
        cd "$REPO_ROOT"
        export PATH="$TOOLS_DIR:$NODE_HOME/bin:$PATH"
        export NPM_CONFIG_CACHE="$TOOLS_DIR/npm-cache"
        export NPM_CONFIG_USERCONFIG=/dev/null
        export npm_config_frozen_lockfile=true
        export PNPM_CONFIG_FROZEN_LOCKFILE=true
        export npm_config_store_dir="$PRIVATE_ROOT/pnpm-store"
        export PNPM_HOME="$TOOLS_DIR/pnpm-home"
        export SKIP_INSTALL_SIMPLE_GIT_HOOKS=1
        "$TOOLS_JUST" install frontend
    ) >> "$INSTALL_LOG" 2>&1
    FRONTEND_RC=$?
else
    FRONTEND_RC=125
fi
if [[ "$BACKEND_RC" == "0" && "$FRONTEND_RC" == "0" ]]; then
    (
        cd "$REPO_ROOT"
        export PATH="$TOOLS_DIR:$NODE_HOME/bin:$PATH"
        export UV_PROJECT_ENVIRONMENT="$RUNTIME_VENV"
        export UV_CACHE_DIR="$TOOLS_DIR/uv-cache"
        export UV_PYTHON_INSTALL_DIR="$PRIVATE_ROOT/python"
        export UV_MANAGED_PYTHON=1
        export UV_PYTHON="$PYTHON_VERSION"
        export UV_FROZEN=1
        export NPM_CONFIG_CACHE="$TOOLS_DIR/npm-cache"
        export NPM_CONFIG_USERCONFIG=/dev/null
        export npm_config_store_dir="$PRIVATE_ROOT/pnpm-store"
        export PNPM_HOME="$TOOLS_DIR/pnpm-home"
        export SKIP_INSTALL_SIMPLE_GIT_HOOKS=1
        "$TOOLS_JUST" --justfile "$FRAMEWORK_SCRIPT_DIR/Justfile" install-runtime-frontend
    ) >> "$INSTALL_LOG" 2>&1
    RUNTIME_FRONTEND_RC=$?
else
    RUNTIME_FRONTEND_RC=125
fi
set -e
chmod 600 "$INSTALL_LOG"

UV_LOCK_AFTER="$(sha256sum "$REPO_ROOT/uv.lock" | awk '{print $1}')"
PNPM_LOCK_AFTER="$(sha256sum "$REPO_ROOT/web/pnpm-lock.yaml" | awk '{print $1}')"
LOCKS_UNCHANGED=false
if [[ "$UV_LOCK_AFTER" == "$UV_LOCK_BEFORE" && "$PNPM_LOCK_AFTER" == "$PNPM_LOCK_BEFORE" ]]; then
    LOCKS_UNCHANGED=true
fi

INSTALL_STATUS=INSTALL_FAILED
if [[ "$BACKEND_RC" == "0" && "$FRONTEND_RC" == "0" && "$RUNTIME_FRONTEND_RC" == "0" && "$LOCKS_UNCHANGED" == "true" ]]; then
    INSTALL_STATUS=INSTALLED
fi
record_runtime_status "$INSTALL_STATUS" "$BACKEND_RC" "$FRONTEND_RC" null unknown
jq --argjson locks_unchanged "$LOCKS_UNCHANGED" --argjson runtime_frontend_exit_code "$RUNTIME_FRONTEND_RC" --arg uv_lock_sha "$UV_LOCK_AFTER" \
   --arg pnpm_lock_sha "$PNPM_LOCK_AFTER" \
   '.install += {runtime_frontend_exit_code:$runtime_frontend_exit_code, lockfiles_unchanged:$locks_unchanged, uv_lock_sha256:$uv_lock_sha, pnpm_lock_sha256:$pnpm_lock_sha}' \
   "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json" > "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json.tmp"
chmod 600 "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json.tmp"
mv "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json.tmp" "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json"

printf 'backend install exit: %s\nfrontend install exit: %s\nprivate runtime frontend install exit: %s\nlockfiles unchanged: %s\n' \
    "$BACKEND_RC" "$FRONTEND_RC" "$RUNTIME_FRONTEND_RC" "$LOCKS_UNCHANGED"
printf 'diagnostic: %s/.runtime/framework/diagnostics.json\nprivate log: %s\n' "$REPO_ROOT" "$INSTALL_LOG"
[[ "$BACKEND_RC" == "0" && "$FRONTEND_RC" == "0" && "$RUNTIME_FRONTEND_RC" == "0" && "$LOCKS_UNCHANGED" == "true" ]] || exit 1
