#!/usr/bin/env bash
set -Eeuo pipefail
readonly app=/mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS
readonly data=/home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c
readonly cache=/home/xurq/.cache/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c
readonly stage="$NGCC_ISOLATED_STAGE"
[[ $(id -u) == 0 && -d "$stage/app" && -f "$stage/app/portable-manifest.json" ]] || exit 2
mount --make-rprivate /
mount --bind "$data/framework" "$stage/framework"
mount -o remount,bind,ro "$stage/framework"
mount --bind "$NGCC_ISOLATED_CONTEXT/native-cache" "$stage/native-cache"
mount -o remount,bind,ro "$stage/native-cache"
mount --bind "$stage/app" "$app"
mount --bind "$stage/data" "$data"
mkdir -p "$data/framework"
mount --bind "$stage/framework" "$data/framework"
mount -o remount,bind,ro "$data/framework"
mount --bind "$stage/native-cache" "$cache/native"
mount -o remount,bind,ro "$cache/native"
mount -t tmpfs tmpfs /run
mount --bind "$stage/helper" /usr/local/libexec/ngcc-network-lab
/usr/sbin/sysctl -q -w net.ipv4.ip_local_reserved_ports=28000-39999
ip link set lo up
readonly python="$data/framework/venv/bin/python"
export PATH="$data/framework/venv/bin:/usr/bin:/bin" HOME=/home/xurq PYTHONPATH="$app"
export NGCC_REDIS_BINARY="$data/framework/redis-7.2.16/bin/redis-server"
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
export NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost
cd "$app"
"$stage/uv" run --no-project --python "$python" python -m deploy.portable.render_helper scripts/network_lab/helper.sh "$stage/helper/helper.sh"
gcc -O2 -Wall -Wextra -Werror scripts/network_lab/launcher.c -o "$stage/helper/enter"
chown root:1000 "$stage/helper/enter"
chmod 4750 "$stage/helper/enter"
chmod 0755 "$stage/helper/helper.sh"
as_user() { setpriv --reuid=1000 --regid=1000 --init-groups "$stage/uv" run --no-project --python "$python" python "$@"; }
server=''
stop_instance() {
    if [[ -n "$server" ]] && kill -0 "$server" 2>/dev/null; then kill -TERM "$server"; wait "$server" || true; fi
    server=''
}
trap 'stop_instance' EXIT
start_instance() {
    (exec setpriv --reuid=1000 --regid=1000 --init-groups "$stage/uv" run --no-project --python "$python" python -m deploy.portable.runtime serve) > "$stage/start.log" 2>&1 &
    server=$!
    for attempt in $(seq 1 900); do
        if as_user -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:19528/", timeout=1)' >/dev/null 2>&1; then return; fi
        if ! kill -0 "$server" 2>/dev/null; then cat "$stage/start.log"; return 1; fi
        sleep 1
    done
    cat "$stage/start.log"
    return 1
}
start_instance
as_user -c 'from native.core.launcher import NativeRunner; print({"native_runner_manifests": {name: len(NativeRunner(name).manifests) for name in ("baseline", "aigis", "kem")}})'
as_user -m deploy.portable.smoke
as_user -m deploy.portable.fixed_smoke
sha256sum "$data/portable/login.json" "$data/portable/settings.json" > "$stage/secrets-before.sha256"
stop_instance
start_instance
sha256sum --check "$stage/secrets-before.sha256"
as_user -m deploy.portable.smoke --reuse-only
stop_instance
echo "Isolated deployment passed; diagnostic files retained at $stage"
