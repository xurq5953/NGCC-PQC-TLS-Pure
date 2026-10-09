#!/usr/bin/env bash
set -Eeuo pipefail

FRAMEWORK_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$FRAMEWORK_SCRIPT_DIR/../../.." && pwd)"
BINDING_FILE="$REPO_ROOT/.plan/repo_binding.local.json"
ENV_LOCK_FILE="$REPO_ROOT/.plan/environment.lock.json"
TOOLS_DIR="$REPO_ROOT/.runtime/tools"
WORKSPACE_FRAMEWORK_DIR="$REPO_ROOT/.runtime/framework"

fail() {
    printf 'framework bootstrap error: %s\n' "$1" >&2
    exit "${2:-1}"
}

for required in jq curl tar sha256sum openssl base64 realpath stat ps setsid ss make; do
    command -v "$required" >/dev/null 2>&1 || fail "required WSL tool is missing: $required"
done

[[ -f "$BINDING_FILE" ]] || fail "repo binding is missing: $BINDING_FILE"
[[ -f "$ENV_LOCK_FILE" ]] || fail "environment lock is missing: $ENV_LOCK_FILE"

RUNTIME_KIND="$(jq -er '.runtime_kind' "$BINDING_FILE")"
WSL_DISTRO="$(jq -er '.wsl_distro' "$BINDING_FILE")"
RUNTIME_REPO_ROOT="$(jq -er '.runtime_repo_root' "$BINDING_FILE")"
RUNTIME_DATA_ROOT="$(jq -er '.runtime_data_root' "$BINDING_FILE")"
RUNTIME_BUILD_ROOT="$(jq -er '.runtime_build_root' "$BINDING_FILE")"
PROJECT_ID="$(jq -er '.project_id' "$ENV_LOCK_FILE")"
REDIS_LOCK_TAG="$(jq -er '.dependencies[] | select(.id == "redis") | .tag' "$ENV_LOCK_FILE")"
REDIS_VERSION="${REDIS_LOCK_TAG#v}"

[[ "$RUNTIME_KIND" == "wsl" ]] || fail "runtime_kind must be wsl"
[[ "$RUNTIME_REPO_ROOT" == "$REPO_ROOT" ]] || fail "runtime_repo_root does not resolve to this workspace"
[[ "$RUNTIME_DATA_ROOT" == /* ]] || fail "runtime_data_root must be an absolute Linux path"
[[ "$RUNTIME_BUILD_ROOT" == /* ]] || fail "runtime_build_root must be an absolute Linux path"
case "$RUNTIME_DATA_ROOT" in
    /mnt/*) fail "runtime_data_root must be on the WSL Linux filesystem, not a mounted Windows volume" ;;
esac
case "$RUNTIME_BUILD_ROOT" in
    /mnt/*) fail "runtime_build_root must be on the WSL Linux filesystem, not a mounted Windows volume" ;;
esac

PRIVATE_ROOT="$RUNTIME_DATA_ROOT/framework"
PRIVATE_BUILD_ROOT="$RUNTIME_BUILD_ROOT/framework"
PRIVATE_LOGS="$PRIVATE_ROOT/logs"
PRIVATE_DATA="$PRIVATE_ROOT/data"
PRIVATE_CONFIG="$PRIVATE_ROOT/config"
RUNTIME_PROJECT="$PRIVATE_ROOT/project"
RUNTIME_FRONTEND="$PRIVATE_ROOT/frontend"
RUNTIME_VENV="$PRIVATE_ROOT/venv"
RUNTIME_REDIS="$PRIVATE_ROOT/redis-$REDIS_VERSION"
RUNTIME_REDIS_SRC="$PRIVATE_ROOT/redis-$REDIS_VERSION-src"
TOOLS_UV="$TOOLS_DIR/uv"
TOOLS_JUST="$TOOLS_DIR/just"
NODE_VERSION="24.16.0"
PYTHON_VERSION="$(jq -er '.dependencies[] | select(.id == "python") | .version' "$ENV_LOCK_FILE")"
PNPM_VERSION="$(jq -er '.dependencies[] | select(.id == "pnpm") | .version' "$ENV_LOCK_FILE")"
NODE_HOME="$TOOLS_DIR/node-v$NODE_VERSION-linux-x64"
PNPM_ROOT="$TOOLS_DIR/pnpm-$PNPM_VERSION"
TOOLS_PNPM="$TOOLS_DIR/pnpm"

[[ ! -L "$REPO_ROOT/.runtime" ]] || fail "refusing a symlinked .runtime directory"
[[ ! -L "$TOOLS_DIR" ]] || fail "refusing a symlinked .runtime/tools directory"
[[ ! -L "$WORKSPACE_FRAMEWORK_DIR" ]] || fail "refusing a symlinked .runtime/framework directory"
mkdir -p "$TOOLS_DIR" "$WORKSPACE_FRAMEWORK_DIR"
chmod 700 "$WORKSPACE_FRAMEWORK_DIR"

if [[ ! -d "$RUNTIME_DATA_ROOT" ]]; then
    fail "runtime_data_root was not created by the binding owner: $RUNTIME_DATA_ROOT"
fi
[[ ! -L "$RUNTIME_DATA_ROOT" ]] || fail "refusing a symlinked runtime_data_root"
[[ "$(stat -c '%u' "$RUNTIME_DATA_ROOT")" == "$(id -u)" ]] || fail "runtime_data_root is not owned by the current WSL user"
[[ "$(stat -c '%a' "$RUNTIME_DATA_ROOT")" == "700" ]] || fail "runtime_data_root permissions must be 0700"
[[ -d "$RUNTIME_BUILD_ROOT" ]] || fail "runtime_build_root was not created by the binding owner: $RUNTIME_BUILD_ROOT"
[[ ! -L "$RUNTIME_BUILD_ROOT" ]] || fail "refusing a symlinked runtime_build_root"
[[ "$(stat -c '%u' "$RUNTIME_BUILD_ROOT")" == "$(id -u)" ]] || fail "runtime_build_root is not owned by the current WSL user"
[[ "$(stat -c '%a' "$RUNTIME_BUILD_ROOT")" == "700" ]] || fail "runtime_build_root permissions must be 0700"
for private_dir in "$PRIVATE_ROOT" "$PRIVATE_LOGS" "$PRIVATE_DATA" "$PRIVATE_CONFIG"; do
    [[ ! -L "$private_dir" ]] || fail "refusing a symlinked private runtime directory: $private_dir"
done
mkdir -p "$PRIVATE_ROOT" "$PRIVATE_LOGS" "$PRIVATE_DATA" "$PRIVATE_CONFIG"
[[ ! -L "$PRIVATE_BUILD_ROOT" ]] || fail "refusing a symlinked private build directory"
mkdir -p "$PRIVATE_BUILD_ROOT"
chmod 700 "$PRIVATE_ROOT" "$PRIVATE_LOGS" "$PRIVATE_DATA" "$PRIVATE_CONFIG" "$PRIVATE_BUILD_ROOT"
umask 077

uv_asset_sha() {
    jq -er '.dependencies[] | select(.id == "uv") | .asset_sha256' "$ENV_LOCK_FILE"
}

just_asset_sha() {
    jq -er '.dependencies[] | select(.id == "just") | .asset_sha256' "$ENV_LOCK_FILE"
}

node_tag() {
    jq -er '.dependencies[] | select(.id == "node") | .tag' "$ENV_LOCK_FILE"
}

node_asset_url() {
    jq -er '.dependencies[] | select(.id == "node") | .asset_url' "$ENV_LOCK_FILE"
}

node_asset_sha() {
    jq -er '.dependencies[] | select(.id == "node") | .asset_sha256' "$ENV_LOCK_FILE"
}

pnpm_asset_url() {
    jq -er '.dependencies[] | select(.id == "pnpm") | .asset_url' "$ENV_LOCK_FILE"
}

pnpm_asset_integrity() {
    jq -er '.dependencies[] | select(.id == "pnpm") | .asset_integrity' "$ENV_LOCK_FILE"
}

record_runtime_status() {
    local status="$1"
    local backend_rc="${2:-null}"
    local frontend_rc="${3:-null}"
    local selftest_rc="${4:-null}"
    local redis_version="${5:-unknown}"
    local assertion_count="${6:-null}"
    local uv_version="unknown" just_version="unknown" node_version="unknown" pnpm_version="unknown"
    local python_version="unknown" python_binary_sha="unknown" python_distribution="unknown"
    local uv_lock_sha="unknown" pnpm_lock_sha="unknown" locks_unchanged=false
    [[ -x "$TOOLS_UV" ]] && uv_version="$("$TOOLS_UV" --version 2>/dev/null | head -n 1 || true)"
    [[ -x "$TOOLS_JUST" ]] && just_version="$("$TOOLS_JUST" --version 2>/dev/null | head -n 1 || true)"
    [[ -x "$NODE_HOME/bin/node" ]] && node_version="$("$NODE_HOME/bin/node" --version 2>/dev/null || true)"
    [[ -x "$TOOLS_PNPM" ]] && pnpm_version="$("$TOOLS_PNPM" --version 2>/dev/null || true)"
    if [[ -x "$RUNTIME_VENV/bin/python" ]]; then
        python_version="$("$RUNTIME_VENV/bin/python" --version 2>&1 | awk '{print $2}')"
        python_binary_sha="$(sha256sum "$(readlink -f "$RUNTIME_VENV/bin/python")" | awk '{print $1}')"
        python_distribution="$(UV_PYTHON_INSTALL_DIR="$PRIVATE_ROOT/python" "$TOOLS_UV" python list --only-installed "$PYTHON_VERSION" 2>/dev/null | awk 'NR==1 {print; exit}')"
        [[ -n "$python_distribution" ]] || python_distribution="uv-managed cpython-$PYTHON_VERSION (python-build-standalone)"
    fi
    [[ -f "$REPO_ROOT/uv.lock" ]] && uv_lock_sha="$(sha256sum "$REPO_ROOT/uv.lock" | awk '{print $1}')"
    [[ -f "$REPO_ROOT/web/pnpm-lock.yaml" ]] && pnpm_lock_sha="$(sha256sum "$REPO_ROOT/web/pnpm-lock.yaml" | awk '{print $1}')"
    if [[ "$uv_lock_sha" == "$(jq -r '.framework_lockfiles["uv.lock"]' "$ENV_LOCK_FILE")" && \
          "$pnpm_lock_sha" == "$(jq -r '.framework_lockfiles["web/pnpm-lock.yaml"]' "$ENV_LOCK_FILE")" ]]; then
        locks_unchanged=true
    fi
    jq -n \
        --arg status "$status" \
        --arg project_id "$PROJECT_ID" \
        --arg distro "$WSL_DISTRO" \
        --arg runtime_data_root "$RUNTIME_DATA_ROOT" \
        --arg runtime_repo_root "$RUNTIME_REPO_ROOT" \
        --arg uv "$uv_version" \
        --arg uv_sha "$(uv_asset_sha 2>/dev/null || true)" \
        --arg just "$just_version" \
        --arg just_sha "$(just_asset_sha 2>/dev/null || true)" \
        --arg node "$node_version" \
        --arg node_tag "$(node_tag 2>/dev/null || true)" \
        --arg node_sha "$(cat "$WORKSPACE_FRAMEWORK_DIR/node-asset.sha256" 2>/dev/null || true)" \
        --arg pnpm "$pnpm_version" \
        --arg python "$python_version" \
        --arg redis "$redis_version" \
        --arg uv_lock_sha "$uv_lock_sha" \
        --arg pnpm_lock_sha "$pnpm_lock_sha" \
        --argjson locks_unchanged "$locks_unchanged" \
        --argjson backend_exit_code "$backend_rc" \
        --argjson frontend_exit_code "$frontend_rc" \
        --argjson selftest_exit_code "$selftest_rc" \
        '{schema_version:1, status:$status, project_id:$project_id, runtime:{kind:"wsl", distro:$distro, repo_root:$runtime_repo_root, data_root:$runtime_data_root}, tools:{uv:{version:$uv, asset_sha256:$uv_sha}, just:{version:$just, asset_sha256:$just_sha}, node:{version:$node, tag:$node_tag, asset_sha256:$node_sha}, python:{version:$python, pin:"3.12.15", provider:"uv-managed CPython via python-build-standalone"}, pnpm:{version:$pnpm}, redis:{version:$redis}}, install:{backend_exit_code:$backend_exit_code, frontend_exit_code:$frontend_exit_code, lockfiles_unchanged:$locks_unchanged, uv_lock_sha256:$uv_lock_sha, pnpm_lock_sha256:$pnpm_lock_sha}, startup_selftest:{exit_code:$selftest_exit_code}, limits:["This is a diagnostic record, not a Plan PASS evidence file."]}' \
        > "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json.tmp"
    jq \
        --argjson assertion_count "$assertion_count" \
        --arg node_url "$(node_asset_url 2>/dev/null || true)" \
        --arg node_sha "$(node_asset_sha 2>/dev/null || true)" \
        --arg pnpm_url "$(pnpm_asset_url 2>/dev/null || true)" \
        --arg pnpm_integrity "$(pnpm_asset_integrity 2>/dev/null || true)" \
        --arg python_binary_sha "$python_binary_sha" \
        --arg python_distribution "$python_distribution" \
        --arg python_asset_url "$(jq -r '.dependencies[] | select(.id == "python") | .asset_url // ""' "$ENV_LOCK_FILE")" \
        --arg python_asset_sha "$(jq -r '.dependencies[] | select(.id == "python") | .asset_sha256 // ""' "$ENV_LOCK_FILE")" \
        --arg python_build "$(jq -r '.dependencies[] | select(.id == "python") | .build // ""' "$ENV_LOCK_FILE")" \
        --arg python_license "$(jq -r '.dependencies[] | select(.id == "python") | .license // ""' "$ENV_LOCK_FILE")" \
        --arg python_license_sha "$(jq -r '.dependencies[] | select(.id == "python") | .license_sha256 // ""' "$ENV_LOCK_FILE")" \
        '.startup_selftest.assertions_passed=$assertion_count
         | .tools.node.asset_url=$node_url
         | .tools.node.asset_sha256=$node_sha
         | .tools.pnpm.asset_url=$pnpm_url
         | .tools.pnpm.asset_integrity=$pnpm_integrity
         | .tools.python.distribution=$python_distribution
         | .tools.python.interpreter_sha256=$python_binary_sha
         | .tools.python.asset_url=$python_asset_url
         | .tools.python.asset_sha256=$python_asset_sha
         | .tools.python.build=$python_build
         | .tools.python.license=$python_license
         | .tools.python.license_sha256=$python_license_sha' \
        "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json.tmp" > "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json.provenance"
    chmod 600 "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json.provenance"
    mv "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json.provenance" "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json.tmp"
    chmod 600 "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json.tmp"
    mv "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json.tmp" "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json"
}
