#!/usr/bin/env bash
set -Eeuo pipefail
source "$(dirname "$0")/common.sh"

COMMAND="${1:-status}"
HTTP_PROBE="$(dirname "$0")/http_probe.py"
ENV_FILE="$RUNTIME_PROJECT/.env"
DB_FILE="$PRIVATE_DATA/fastsoyadmin.sqlite3"
REDIS_CONF="$PRIVATE_CONFIG/redis.conf"
REDIS_PID="$PRIVATE_DATA/redis.pid"
REDIS_META="$PRIVATE_DATA/redis.pid.meta"
BACKEND_PID="$PRIVATE_DATA/backend.pid"
BACKEND_META="$PRIVATE_DATA/backend.pid.meta"
FRONTEND_PID="$PRIVATE_DATA/frontend.pid"
FRONTEND_META="$PRIVATE_DATA/frontend.pid.meta"
BACKEND_LOG="$PRIVATE_LOGS/backend.log"
FRONTEND_LOG="$PRIVATE_LOGS/frontend.log"
REDIS_LOG="$PRIVATE_LOGS/redis.log"
REDIS_URL_VALUE=""
REDIS_PASSWORD=""

tools_ready() {
    [[ -x "$TOOLS_UV" ]] || fail "uv is not installed; run framework Justfile target install"
    [[ -x "$TOOLS_JUST" ]] || fail "just is not installed; run framework Justfile target install"
    [[ -x "$TOOLS_PNPM" ]] || fail "pnpm is not installed; run framework Justfile target install"
    [[ -x "$NODE_HOME/bin/node" ]] || fail "Node is not installed; run framework Justfile target install"
    [[ -d "$RUNTIME_VENV" ]] || fail "backend dependencies are not installed; run framework Justfile target install"
    [[ -d "$REPO_ROOT/web/node_modules" ]] || fail "frontend dependencies are not installed; run framework Justfile target install"
}

sync_runtime_sources() {
    mkdir -p "$RUNTIME_PROJECT" "$RUNTIME_FRONTEND"
    cp -a "$REPO_ROOT/app" "$RUNTIME_PROJECT/"
    cp -a "$REPO_ROOT/static" "$RUNTIME_PROJECT/"
    cp -p "$REPO_ROOT/pyproject.toml" "$REPO_ROOT/uv.lock" "$REPO_ROOT/justfile" "$REPO_ROOT/README.md" "$RUNTIME_PROJECT/"
    tar -C "$REPO_ROOT/web" \
        --exclude='./.env.local' --exclude='./.env.*.local' --exclude='./node_modules' \
        --exclude='./dist' --exclude='./dist-ssr' --exclude='./coverage' --exclude='./.git' \
        --exclude='**/.env.local' --exclude='**/.env.*.local' \
        -cf - . | tar -C "$RUNTIME_FRONTEND" -xf -
    if [[ -L "$RUNTIME_FRONTEND/node_modules" ]]; then
        [[ "$(readlink -f "$RUNTIME_FRONTEND/node_modules")" == "$(readlink -f "$REPO_ROOT/web/node_modules")" ]] || \
            fail "runtime frontend node_modules symlink points outside the expected root installation"
        rm -f -- "$RUNTIME_FRONTEND/node_modules"
    fi
    mkdir -p "$RUNTIME_FRONTEND/node_modules"
    chmod 700 "$RUNTIME_PROJECT" "$RUNTIME_FRONTEND"
    [[ -e "$RUNTIME_PROJECT/.env" ]] || create_runtime_config
    create_frontend_env
}

create_runtime_config() {
    local redis_secret app_secret
    redis_secret="$(openssl rand -hex 32)"
    app_secret="$(openssl rand -hex 32)"
    cat > "$RUNTIME_PROJECT/.env" <<EOF
SECRET_KEY=$app_secret
DB_URL=sqlite:///$DB_FILE?busy_timeout=5000&journal_mode=WAL
REDIS_URL=redis://:$redis_secret@127.0.0.1:16379/0
APP_DEBUG=false
RADAR_ENABLED=false
GUARD_ENABLED=true
BASE_DIR=$RUNTIME_PROJECT
PROJECT_ROOT=$RUNTIME_PROJECT/app
LOGS_ROOT=$PRIVATE_LOGS/
STATIC_ROOT=$RUNTIME_PROJECT/static/
EOF
    printf 'bind 127.0.0.1\nport 16379\nprotected-mode yes\nrequirepass %s\ndaemonize yes\npidfile %s\nlogfile %s\ndir %s\nsave ""\nappendonly no\n' \
        "$redis_secret" "$REDIS_PID" "$REDIS_LOG" "$PRIVATE_DATA" > "$REDIS_CONF"
    chmod 600 "$RUNTIME_PROJECT/.env" "$REDIS_CONF"
}

create_frontend_env() {
    cat > "$RUNTIME_FRONTEND/.env.test" <<EOF
VITE_HTTP_PROXY=Y
VITE_PROXY_LOG=N
VITE_SERVICE_BASE_URL=http://127.0.0.1:19999/api/v1
VITE_OTHER_SERVICE_BASE_URL={}
VITE_BASE_URL=/
VITE_APP_TITLE=FastSoyAdmin
VITE_APP_DESC=FastSoyAdmin isolated P01 runtime
VITE_AUTH_ROUTE_MODE=dynamic
VITE_SERVICE_SUCCESS_CODE=0000
VITE_SERVICE_LOGOUT_CODES=2100,2101,2104,2105
VITE_SERVICE_MODAL_LOGOUT_CODES=2102,2106
VITE_SERVICE_EXPIRED_TOKEN_CODES=2103
VITE_ROUTER_HISTORY_MODE=history
VITE_AUTOMATICALLY_DETECT_UPDATE=N
VITE_STORAGE_PREFIX=SOY_P01_
EOF
    chmod 600 "$RUNTIME_FRONTEND/.env.test"
}

install_runtime_frontend() {
    tools_ready
    sync_runtime_sources
    local lock_before lock_after
    [[ ! -L "$RUNTIME_FRONTEND/node_modules" ]] || fail "runtime frontend node_modules must be a private directory"
    if [[ -s "$RUNTIME_FRONTEND/node_modules/.modules.yaml" ]]; then
        printf 'private frontend dependencies are already installed\n'
        return 0
    fi
    lock_before="$(sha256sum "$RUNTIME_FRONTEND/pnpm-lock.yaml" | awk '{print $1}')"
    (
        cd "$RUNTIME_FRONTEND"
        export PATH="$TOOLS_DIR:$NODE_HOME/bin:$PATH"
        export NPM_CONFIG_CACHE="$TOOLS_DIR/npm-cache"
        export NPM_CONFIG_USERCONFIG=/dev/null
        export npm_config_store_dir="$PRIVATE_ROOT/pnpm-store"
        export PNPM_HOME="$TOOLS_DIR/pnpm-home"
        export SKIP_INSTALL_SIMPLE_GIT_HOOKS=1
        "$TOOLS_PNPM" install --frozen-lockfile
    ) > "$PRIVATE_LOGS/runtime-frontend-install.log" 2>&1 || {
        chmod 600 "$PRIVATE_LOGS/runtime-frontend-install.log"
        fail "private frontend dependency install failed; see runtime-frontend-install.log"
    }
    chmod 600 "$PRIVATE_LOGS/runtime-frontend-install.log"
    lock_after="$(sha256sum "$RUNTIME_FRONTEND/pnpm-lock.yaml" | awk '{print $1}')"
    [[ "$lock_before" == "$lock_after" ]] || fail "private frontend frozen install changed its copied lockfile"
    [[ -s "$RUNTIME_FRONTEND/node_modules/.modules.yaml" ]] || fail "private pnpm install did not create its workspace modules metadata"
}

redis_source_record() {
    jq -er '.dependencies[] | select(.id == "redis")' "$ENV_LOCK_FILE"
}

prepare_redis() {
    local redis_record source_dir commit archive_sha source_path expected_version
    redis_record="$(redis_source_record)"
    source_dir="$(jq -er '.source_directory' <<< "$redis_record")"
    commit="$(jq -er '.commit' <<< "$redis_record")"
    archive_sha="$(jq -er '.source_archive_sha256' <<< "$redis_record")"
    expected_version="$(jq -er '.tag' <<< "$redis_record" | sed 's/^v//')"
    source_path="$REPO_ROOT/$source_dir"
    [[ -d "$source_path/.git" ]] || fail "locked Redis source checkout is missing: $source_path"
    [[ "$(git -C "$source_path" rev-parse HEAD)" == "$commit" ]] || fail "Redis checkout HEAD does not match the environment lock"

    RUNTIME_REDIS="$PRIVATE_ROOT/redis-$expected_version"
    local redis_build_tree="$PRIVATE_BUILD_ROOT/redis-$expected_version-$commit"
    RUNTIME_REDIS_SRC="$redis_build_tree/source"

    if [[ -x "$RUNTIME_REDIS/bin/redis-server" ]] && \
       "$RUNTIME_REDIS/bin/redis-server" --version | grep -Fq "v=$expected_version"; then
        return 0
    fi

    [[ ! -L "$redis_build_tree" && ! -L "$RUNTIME_REDIS_SRC" ]] || fail "refusing a symlinked Redis build tree"
    mkdir -p "$redis_build_tree" "$RUNTIME_REDIS_SRC"
    chmod 700 "$redis_build_tree" "$RUNTIME_REDIS_SRC"
    local archive_path
    archive_path="$redis_build_tree/redis-$expected_version.tar"
    if [[ -f "$archive_path" ]]; then
        printf '%s  %s\n' "$archive_sha" "$archive_path" | sha256sum --check --status || fail "cached Redis Git archive SHA-256 mismatch"
    else
        git -c core.autocrlf=false -c core.eol=lf -C "$source_path" archive --format=tar "$commit" > "$archive_path"
        chmod 600 "$archive_path"
        printf '%s  %s\n' "$archive_sha" "$archive_path" | sha256sum --check --status || fail "locked Redis Git archive SHA-256 mismatch"
    fi
    tar -xf "$archive_path" -C "$RUNTIME_REDIS_SRC"
    make -C "$RUNTIME_REDIS_SRC" -j4 BUILD_TLS=no > "$PRIVATE_LOGS/redis-build.log" 2>&1 || fail "Redis build failed; see private redis-build.log"
    chmod 600 "$PRIVATE_LOGS/redis-build.log"
    mkdir -p "$RUNTIME_REDIS/bin"
    install -m 0755 "$RUNTIME_REDIS_SRC/src/redis-server" "$RUNTIME_REDIS/bin/redis-server"
    install -m 0755 "$RUNTIME_REDIS_SRC/src/redis-cli" "$RUNTIME_REDIS/bin/redis-cli"
    [[ "$("$RUNTIME_REDIS/bin/redis-server" --version | sed -n 's/.*v=\([^ ]*\).*/\1/p')" == "$expected_version" ]] || fail "built Redis version did not match lock"
}

runtime_env() {
    [[ -f "$ENV_FILE" ]] || fail "private runtime config is missing; call start or db-init first"
    local key value
    while IFS='=' read -r key value; do
        case "$key" in
            SECRET_KEY|DB_URL|REDIS_URL|APP_DEBUG|RADAR_ENABLED|GUARD_ENABLED|BASE_DIR|PROJECT_ROOT|LOGS_ROOT|STATIC_ROOT)
                export "$key=$value"
                ;;
            *) fail "unexpected key in private runtime config" ;;
        esac
    done < "$ENV_FILE"
    export UV_PROJECT_ENVIRONMENT="$RUNTIME_VENV"
    # Business modules use the bound workspace's contract/native packages.
    # The staged framework remains the working directory and app source.
    export PYTHONPATH="$REPO_ROOT:$RUNTIME_PROJECT"
    export UV_PYTHON_INSTALL_DIR="$PRIVATE_ROOT/python"
    export UV_MANAGED_PYTHON=1
    export UV_PYTHON=3.12.15
    export UV_NO_SYNC=1
    export UV_CACHE_DIR="$TOOLS_DIR/uv-cache"
    export PATH="$TOOLS_DIR:$NODE_HOME/bin:$PATH"
}

db_init() {
    tools_ready
    prepare_redis
    sync_runtime_sources
    runtime_env
    mkdir -p "$PRIVATE_DATA"
    chmod 700 "$PRIVATE_DATA"
    if [[ -e "$DB_FILE" || -d "$RUNTIME_PROJECT/migrations/app_system" ]]; then
        printf 'database initialization skipped: isolated runtime already has DB/migration state; no reset attempted\n'
        return 0
    fi
    (cd "$RUNTIME_PROJECT" && "$TOOLS_JUST" db-init) > "$PRIVATE_LOGS/db-init.log" 2>&1 || {
        chmod 600 "$PRIVATE_LOGS/db-init.log"
        fail "isolated just db-init failed; no --force/reset was used; see private db-init.log"
    }
    chmod 600 "$PRIVATE_LOGS/db-init.log"
    [[ -f "$DB_FILE" ]] || fail "just db-init returned success but the private SQLite database is absent"
    [[ -d "$RUNTIME_PROJECT/migrations/app_system" ]] || fail "just db-init returned success but isolated app_system migrations are absent"
    printf 'isolated SQLite database and migrations initialized under runtime_data_root/framework\n'
}

proc_starttime() {
    local pid="$1"
    local stat_line rest
    stat_line="$(cat "/proc/$pid/stat")" || return 1
    rest="${stat_line##*) }"
    local -a fields
    read -r -a fields <<< "$rest"
    [[ "${#fields[@]}" -ge 20 ]] || return 1
    printf '%s\n' "${fields[19]}"
}

proc_pgid() {
    local pid="$1" stat_line rest
    stat_line="$(cat "/proc/$pid/stat")" || return 1
    rest="${stat_line##*) }"
    local -a fields
    read -r -a fields <<< "$rest"
    [[ "${#fields[@]}" -ge 3 ]] || return 1
    printf '%s\n' "${fields[2]}"
}

proc_command() {
    tr '\0' ' ' < "/proc/$1/cmdline"
}

proc_state() {
    local pid="$1" stat_line rest
    stat_line="$(cat "/proc/$pid/stat")" || return 1
    rest="${stat_line##*) }"
    local -a fields
    read -r -a fields <<< "$rest"
    [[ "${#fields[@]}" -ge 1 ]] || return 1
    printf '%s\n' "${fields[0]}"
}

process_group_live() {
    local target_pgid="$1" stat_path stat_line rest state ppid pgid
    for stat_path in /proc/[0-9]*/stat; do
        [[ -r "$stat_path" ]] || continue
        stat_line="$(cat "$stat_path" 2>/dev/null)" || continue
        rest="${stat_line##*) }"
        read -r state ppid pgid _ <<< "$rest"
        if [[ "$pgid" == "$target_pgid" && "$state" != Z && "$state" != X && "$state" != x ]]; then
            return 0
        fi
    done
    return 1
}

write_process_meta() {
    local pid="$1" meta_file="$2"
    local starttime exe command cwd
    starttime="$(proc_starttime "$pid")" || fail "could not read process start time for pid $pid"
    exe="$(readlink -f "/proc/$pid/exe")" || fail "could not resolve executable for pid $pid"
    command="$(proc_command "$pid")" || fail "could not read command line for pid $pid"
    cwd="$(readlink -f "/proc/$pid/cwd")" || fail "could not resolve process working directory for pid $pid"
    printf '%s\n%s\n%s\n%s\n%s\n' "$pid" "$starttime" "$exe" "$command" "$cwd" > "$meta_file.tmp"
    chmod 600 "$meta_file.tmp"
    mv "$meta_file.tmp" "$meta_file"
}

process_owned() {
    local pid_file="$1" meta_file="$2" expected_exe="$3" marker="$4" expected_cwd="$5" require_group="$6" allow_zombie="${7:-false}"
    [[ -s "$pid_file" && -s "$meta_file" ]] || return 1
    local pid saved_pid saved_start saved_exe saved_command saved_cwd current_start current_exe current_command current_cwd current_state
    pid="$(cat "$pid_file")"
    [[ "$pid" =~ ^[0-9]+$ && -r "/proc/$pid/stat" && -r "/proc/$pid/cmdline" ]] || return 1
    {
        IFS= read -r saved_pid
        IFS= read -r saved_start
        IFS= read -r saved_exe
        IFS= read -r saved_command
        IFS= read -r saved_cwd
    } < "$meta_file"
    [[ "$saved_pid" == "$pid" ]] || return 1
    current_start="$(proc_starttime "$pid")" || return 1
    [[ "$saved_start" == "$current_start" ]] || return 1
    current_state="$(proc_state "$pid")" || return 1
    if [[ "$current_state" == Z ]]; then
        [[ "$allow_zombie" == true && "$saved_command" == *"$marker"* ]] || return 1
    elif [[ "$current_state" == X || "$current_state" == x ]]; then
        return 1
    fi
    current_exe="$(readlink -f "/proc/$pid/exe")" || return 1
    [[ "$saved_exe" == "$current_exe" && "$expected_exe" == "$current_exe" ]] || return 1
    if [[ "$current_state" != Z ]]; then
        current_command="$(proc_command "$pid")" || return 1
        [[ "$saved_command" == "$current_command" && "$current_command" == *"$marker"* ]] || return 1
    fi
    current_cwd="$(readlink -f "/proc/$pid/cwd")" || return 1
    [[ "$saved_cwd" == "$current_cwd" && "$current_cwd" == "$expected_cwd" ]] || return 1
    if [[ "$require_group" == true ]]; then
        [[ "$(proc_pgid "$pid")" == "$pid" ]] || return 1
    fi
}

pid_group_alive() {
    local pid
    process_owned "$BACKEND_PID" "$BACKEND_META" "$(readlink -f "$TOOLS_UV")" "--port 19999" "$RUNTIME_PROJECT" true || return 1
    pid="$(cat "$BACKEND_PID")"
    process_group_live "$pid"
}

frontend_group_alive() {
    local pid
    process_owned "$FRONTEND_PID" "$FRONTEND_META" "$(readlink -f "$NODE_HOME/bin/node")" "--port 19527" "$RUNTIME_FRONTEND" true || return 1
    pid="$(cat "$FRONTEND_PID")"
    process_group_live "$pid"
}

redis_process_alive() {
    process_owned "$REDIS_PID" "$REDIS_META" "$(readlink -f "$RUNTIME_REDIS/bin/redis-server")" "16379" "$PRIVATE_DATA" false
}

assert_port_free() {
    local port="$1" service="$2" listener
    listener="$(ss -H -ltn "( sport = :$port )")"
    if [[ -n "$listener" ]]; then
        printf 'port %s for %s is occupied by another listener:\n%s\n' "$port" "$service" "$listener" >&2
        fail "will not stop or signal the existing listener"
    fi
}

wait_for_http() {
    local url="$1"
    local expected="$2"
    local path="$3"
    local index
    for index in $(seq 1 40); do
        if "$TOOLS_UV" run --no-sync "$RUNTIME_VENV/bin/python" "$HTTP_PROBE" fetch "$url" "$path" "$expected" >/dev/null 2>&1; then
            return 0
        fi
        sleep 0.5
    done
    return 1
}

start_one() {
    local name="$1"
    local pid_file="$2"
    local meta_file="$3"
    local log_file="$4"
    local expected_exe="$5"
    local marker="$6"
    local expected_cwd="$7"
    shift 7
    if [[ -e "$pid_file" || -e "$meta_file" ]]; then
        if process_owned "$pid_file" "$meta_file" "$expected_exe" "$marker" "$expected_cwd" true; then
            return 0
        fi
        local stale_pid
        stale_pid="$(cat "$pid_file" 2>/dev/null || true)"
        local stale_state
        stale_state="$(proc_state "$stale_pid" 2>/dev/null || true)"
        if [[ "$stale_pid" =~ ^[0-9]+$ ]] && ! process_group_live "$stale_pid" && \
           { [[ ! -e "/proc/$stale_pid" ]] || [[ "$stale_state" == Z ]]; }; then
            rm -f -- "$pid_file" "$meta_file"
        else
            fail "$name PID metadata does not match a fully stopped process group; refusing to signal or replace it"
        fi
    fi
    setsid nohup "$@" >> "$log_file" 2>&1 < /dev/null &
    local pid=$!
    printf '%s\n' "$pid" > "$pid_file"
    chmod 600 "$pid_file" "$log_file"
    for _ in $(seq 1 30); do
        if ! kill -0 "$pid" 2>/dev/null; then
            fail "$name process exited during startup; see private log"
        fi
        if [[ "$(proc_pgid "$pid" 2>/dev/null || true)" == "$pid" ]] && \
           [[ "$(readlink -f "/proc/$pid/exe" 2>/dev/null || true)" == "$expected_exe" ]] && \
           [[ "$(proc_command "$pid" 2>/dev/null || true)" == *"$marker"* ]] && \
           [[ "$(readlink -f "/proc/$pid/cwd" 2>/dev/null || true)" == "$expected_cwd" ]]; then
            write_process_meta "$pid" "$meta_file"
            return 0
        fi
        sleep 0.1
    done
    fail "$name did not start with the expected executable, command marker, and process group"
}

start_redis() {
    if [[ -e "$REDIS_PID" || -e "$REDIS_META" ]]; then
        if redis_process_alive; then
            return 0
        fi
        local stale_pid stale_state
        stale_pid="$(cat "$REDIS_PID" 2>/dev/null || true)"
        stale_state="$(proc_state "$stale_pid" 2>/dev/null || true)"
        if [[ "$stale_pid" =~ ^[0-9]+$ ]] && { [[ ! -e "/proc/$stale_pid" ]] || [[ "$stale_state" == Z ]]; }; then
            rm -f -- "$REDIS_PID" "$REDIS_META"
        else
            fail "isolated Redis PID metadata does not match a stopped process; refusing to signal or replace it"
        fi
    fi
    assert_port_free 16379 Redis
    "$RUNTIME_REDIS/bin/redis-server" "$REDIS_CONF" > /dev/null
    for _ in $(seq 1 30); do
        if [[ -s "$REDIS_PID" ]]; then
            local pid current_exe current_cmd
            pid="$(cat "$REDIS_PID")"
            [[ "$pid" =~ ^[0-9]+$ ]] || fail "isolated Redis PID file is malformed"
            current_exe="$(readlink -f "/proc/$pid/exe" 2>/dev/null || true)"
            current_cmd="$(proc_command "$pid" 2>/dev/null || true)"
            if [[ "$current_exe" == "$(readlink -f "$RUNTIME_REDIS/bin/redis-server")" && "$current_cmd" == *16379* && \
                  "$(readlink -f "/proc/$pid/cwd" 2>/dev/null || true)" == "$PRIVATE_DATA" ]]; then
                write_process_meta "$pid" "$REDIS_META"
                return 0
            fi
            fail "Redis PID file does not identify the locked project's server process"
        fi
        sleep 0.2
    done
    fail "isolated Redis failed to create its private PID file"
}

start_services() {
    tools_ready
    prepare_redis
    sync_runtime_sources
    [[ -s "$RUNTIME_FRONTEND/node_modules/.modules.yaml" ]] || fail "private frontend dependencies are missing; run framework Justfile target install-runtime-frontend before offline start"
    runtime_env
    db_init
    runtime_env

    start_redis
    for _ in $(seq 1 30); do
        if REDISCLI_AUTH="$(sed -n 's/^REDIS_URL=redis:\/\/:\([^@]*\)@.*/\1/p' "$ENV_FILE")" \
           "$RUNTIME_REDIS/bin/redis-cli" -h 127.0.0.1 -p 16379 ping 2>/dev/null | grep -qx PONG; then
            break
        fi
        sleep 0.2
    done
    REDISCLI_AUTH="$(sed -n 's/^REDIS_URL=redis:\/\/:\([^@]*\)@.*/\1/p' "$ENV_FILE")" \
        "$RUNTIME_REDIS/bin/redis-cli" -h 127.0.0.1 -p 16379 ping 2>/dev/null | grep -qx PONG || fail "isolated Redis did not become ready"

    if ! pid_group_alive; then
        assert_port_free 19999 backend
        (
            cd "$RUNTIME_PROJECT"
            runtime_env
            export WORKERS=1
            start_one backend "$BACKEND_PID" "$BACKEND_META" "$BACKEND_LOG" "$(readlink -f "$TOOLS_UV")" "--port 19999" "$RUNTIME_PROJECT" \
                "$TOOLS_UV" run --no-sync "$RUNTIME_VENV/bin/python" -m granian --interface asgi --host 127.0.0.1 --port 19999 --workers 1 app:app
        )
    fi
    wait_for_http "http://127.0.0.1:19999/health" ok "$PRIVATE_DATA/backend-health.json" || fail "backend health endpoint did not become ready"

    if ! frontend_group_alive; then
        assert_port_free 19527 frontend
        (
            cd "$RUNTIME_FRONTEND"
            export PATH="$TOOLS_DIR:$NODE_HOME/bin:$PATH"
            export NPM_CONFIG_CACHE="$TOOLS_DIR/npm-cache"
            export npm_config_store_dir="$PRIVATE_ROOT/pnpm-store"
            export VITE_SERVICE_BASE_URL=http://127.0.0.1:19999/api/v1
            export VITE_HTTP_PROXY=Y VITE_PROXY_LOG=N
            export VITE_SERVICE_SUCCESS_CODE=0000
            export VITE_AUTH_ROUTE_MODE=dynamic
            start_one frontend "$FRONTEND_PID" "$FRONTEND_META" "$FRONTEND_LOG" "$(readlink -f "$NODE_HOME/bin/node")" "--port 19527" "$RUNTIME_FRONTEND" \
                "$TOOLS_PNPM" dev --host 127.0.0.1 --port 19527 --strictPort --open=false
        )
    fi
    wait_for_http "http://127.0.0.1:19527/login" 'id="app"' "$PRIVATE_DATA/frontend-login.html" || fail "frontend login route did not return the application shell"
    chmod 600 "$PRIVATE_DATA/backend-health.json" "$PRIVATE_DATA/frontend-login.html"
    record_runtime_status RUNNING 0 0 null "$($RUNTIME_REDIS/bin/redis-server --version | sed -n 's/.*v=\([^ ]*\).*/\1/p')"
    printf 'backend=http://127.0.0.1:19999 (pid %s)\nfrontend=http://127.0.0.1:19527/login (pid %s)\nredis=127.0.0.1:16379 (isolated)\n' \
        "$(cat "$BACKEND_PID")" "$(cat "$FRONTEND_PID")"
}

stop_group() {
    local name="$1"
    local pid_file="$2"
    local meta_file="$3" expected_exe="$4" marker="$5" expected_cwd="$6"
    if [[ ! -e "$pid_file" && ! -e "$meta_file" ]]; then
        return 0
    fi
    process_owned "$pid_file" "$meta_file" "$expected_exe" "$marker" "$expected_cwd" true true || \
        fail "$name process identity changed or PID was reused; refusing to signal it"
    local pid
    pid="$(cat "$pid_file")"
    if process_group_live "$pid"; then
        kill -TERM -- "-$pid" 2>/dev/null || true
    fi
    for _ in $(seq 1 40); do
        if ! process_group_live "$pid"; then
            rm -f "$pid_file"
            rm -f "$meta_file"
            printf '%s stopped\n' "$name"
            return 0
        fi
        sleep 0.25
    done
    process_owned "$pid_file" "$meta_file" "$expected_exe" "$marker" "$expected_cwd" true true || \
        fail "$name identity changed during graceful stop; refusing to send a second signal"
    if process_group_live "$pid"; then
        kill -KILL -- "-$pid" 2>/dev/null || true
    fi
    for _ in $(seq 1 40); do
        if ! process_group_live "$pid"; then
            rm -f "$pid_file" "$meta_file"
            printf '%s stopped after a verified forced shutdown\n' "$name"
            return 0
        fi
        sleep 0.1
    done
    fail "$name process group remained alive after verified TERM and KILL signals"
}

stop_services() {
    stop_group frontend "$FRONTEND_PID" "$FRONTEND_META" "$(readlink -f "$NODE_HOME/bin/node")" "--port 19527" "$RUNTIME_FRONTEND"
    stop_group backend "$BACKEND_PID" "$BACKEND_META" "$(readlink -f "$TOOLS_UV")" "--port 19999" "$RUNTIME_PROJECT"
    if [[ -e "$REDIS_PID" || -e "$REDIS_META" ]]; then
        local pid redis_state
        process_owned "$REDIS_PID" "$REDIS_META" "$(readlink -f "$RUNTIME_REDIS/bin/redis-server")" "16379" "$PRIVATE_DATA" false true || \
            fail "Redis process identity changed or PID was reused; refusing to signal it"
        pid="$(cat "$REDIS_PID")"
        redis_state="$(proc_state "$pid")"
        if [[ "$redis_state" != Z ]]; then
            kill -TERM "$pid" 2>/dev/null || true
        fi
        for _ in $(seq 1 40); do
            redis_state="$(proc_state "$pid" 2>/dev/null || true)"
            if [[ ! -r "/proc/$pid/stat" || "$redis_state" == Z ]]; then
                rm -f "$REDIS_PID" "$REDIS_META"
                break
            fi
            sleep 0.25
        done
        redis_state="$(proc_state "$pid" 2>/dev/null || true)"
        if [[ -r "/proc/$pid/stat" && "$redis_state" != Z ]]; then
            process_owned "$REDIS_PID" "$REDIS_META" "$(readlink -f "$RUNTIME_REDIS/bin/redis-server")" "16379" "$PRIVATE_DATA" false true || \
                fail "Redis identity changed during graceful stop; refusing to send a second signal"
            kill -KILL "$pid" 2>/dev/null || true
            for _ in $(seq 1 40); do
                redis_state="$(proc_state "$pid" 2>/dev/null || true)"
                if [[ ! -r "/proc/$pid/stat" || "$redis_state" == Z ]]; then
                    rm -f "$REDIS_PID" "$REDIS_META"
                    break
                fi
                sleep 0.1
            done
        fi
        redis_state="$(proc_state "$pid" 2>/dev/null || true)"
        [[ ! -r "/proc/$pid/stat" || "$redis_state" == Z ]] || fail "isolated Redis did not stop after verified TERM and KILL signals"
    fi
    if [[ -f "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json" ]]; then
        jq '.status = "STOPPED"' "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json" > "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json.tmp"
        chmod 600 "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json.tmp"
        mv "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json.tmp" "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json"
    else
        record_runtime_status STOPPED null null null unknown
    fi
}

selftest() {
    start_services
    local assertions
    assertions="$("$TOOLS_UV" run --no-sync "$RUNTIME_VENV/bin/python" "$HTTP_PROBE" selftest)" || fail "direct-loopback HTTP self-test failed"
    [[ "$assertions" =~ ^[0-9]+$ && "$assertions" -eq 7 ]] || fail "direct-loopback HTTP self-test returned an unexpected assertion count"
    record_runtime_status SELFTEST_PASS 0 0 0 "$("$RUNTIME_REDIS/bin/redis-server" --version | sed -n 's/.*v=\([^ ]*\).*/\1/p')" "$assertions"
    printf 'selftest assertions passed: %s (direct loopback, backend health/auth, nonempty routes, login shell, compiled Vite modules)\n' "$assertions"
    printf 'HTTP probes: 127.0.0.1:19999 backend, 127.0.0.1:19527 frontend; token retained in memory only; no redirects or proxy\n'
}

doctor() {
    printf 'repo_root=%s\nruntime_data_root=%s\n' "$REPO_ROOT" "$RUNTIME_DATA_ROOT"
    printf 'tool versions:\n'
    "$TOOLS_UV" --version
    "$TOOLS_JUST" --version
    "$NODE_HOME/bin/node" --version
    "$TOOLS_PNPM" --version
    printf 'private directory modes:\n'
    stat -c '%a %n' "$RUNTIME_DATA_ROOT" "$PRIVATE_ROOT" "$PRIVATE_DATA" "$PRIVATE_CONFIG" "$PRIVATE_LOGS"
    printf 'reserved ports:\n'
    ss -ltn '( sport = :16379 or sport = :19999 or sport = :19527 )' || true
    printf 'lock digests:\n'
    sha256sum "$REPO_ROOT/uv.lock" "$REPO_ROOT/web/pnpm-lock.yaml"
}

status() {
    printf 'runtime status: '
    if pid_group_alive && frontend_group_alive; then
        printf 'RUNNING\n'
    else
        printf 'STOPPED or PARTIAL\n'
    fi
    if [[ -f "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json" ]]; then
        jq '{status, tools, install, startup_selftest}' "$WORKSPACE_FRAMEWORK_DIR/diagnostics.json"
    fi
}

case "$COMMAND" in
    redis-start)
        [[ -x "$RUNTIME_REDIS/bin/redis-server" && -x "$RUNTIME_REDIS/bin/redis-cli" ]] || fail "prepared Redis is missing; complete framework installation first"
        [[ -f "$REDIS_CONF" && ! -L "$REDIS_CONF" && "$(stat -c '%u' "$REDIS_CONF")" == "$(id -u)" && "$(stat -c '%a' "$REDIS_CONF")" == 600 ]] || fail "private Redis configuration is missing or unsafe"
        runtime_env
        start_redis
        for _ in $(seq 1 30); do
            if REDISCLI_AUTH="$(sed -n 's/^REDIS_URL=redis:\/\/:\([^@]*\)@.*/\1/p' "$ENV_FILE")" \
                "$RUNTIME_REDIS/bin/redis-cli" -h 127.0.0.1 -p 16379 ping 2>/dev/null | grep -qx PONG; then
                break
            fi
            sleep 0.2
        done
        REDISCLI_AUTH="$(sed -n 's/^REDIS_URL=redis:\/\/:\([^@]*\)@.*/\1/p' "$ENV_FILE")" \
            "$RUNTIME_REDIS/bin/redis-cli" -h 127.0.0.1 -p 16379 ping 2>/dev/null | grep -qx PONG || fail "isolated Redis did not become ready"
        printf 'Redis dependency ready (127.0.0.1:16379)\n'
        ;;
    db-init) db_init ;;
    install-runtime-frontend) install_runtime_frontend ;;
    start) start_services ;;
    stop) stop_services ;;
    selftest) selftest ;;
    status) status ;;
    doctor) doctor ;;
    *) fail "unknown command: $COMMAND (expected install|install-runtime-frontend|db-init|start|redis-start|stop|selftest|status|doctor)" ;;
esac
