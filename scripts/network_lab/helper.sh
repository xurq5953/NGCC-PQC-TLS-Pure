#!/bin/bash -p
# Installed root-owned; invoked only through the fixed setuid launcher.
set -Eeuo pipefail
umask 077
readonly DATA=/home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c
readonly REPO=/mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS
readonly STATE=/run/ngcc-network-lab
readonly PREFIX="$REPO/.runtime/crypto/install"
readonly BENCH="$DATA/benchmark"
readonly OP="${1:-}"
fail() { printf '{"error":"%s"}\n' "$1" >&2; exit 2; }
[[ "$EUID" == 0 && "$UID" == 1000 ]] || fail WRONG_IDENTITY
if [[ "$OP" == prepare-runtime && $# == 1 ]]; then
    # Restore volatile boot state only through this explicit start operation.
    # Never compile/install code or load a caller-selected module as root.
    readonly MODULE=/usr/local/libexec/ngcc-network-lab/sch_netem.ko
    [[ "$(uname -r)" == 5.15.167.4-microsoft-standard-WSL2 ]] || fail KERNEL_MISMATCH
    [[ -f "$MODULE" && ! -L "$MODULE" && "$(stat -c '%u:%a:%h' "$MODULE")" == 0:444:1 ]] || fail MODULE_OWNERSHIP_CHANGED
    [[ "$(sha256sum "$MODULE" | cut -d ' ' -f 1)" == c28f61da348b3b1f8fca3408abd9f054bfd9f8700f98341caa91b99f861472ca ]] || fail MODULE_CHANGED
    if [[ ! -d /sys/module/sch_netem ]]; then /usr/sbin/insmod "$MODULE"; fi
    [[ "$(cat /sys/module/sch_netem/srcversion)" == B618FB8E5570E99C444AFBD ]] || fail MODULE_SOURCE_CHANGED
    [[ ! -L "$STATE" ]] || fail STATE_UNAVAILABLE
    if [[ ! -e "$STATE" ]]; then /usr/bin/install -d -o root -g root -m 0700 "$STATE"; fi
    [[ -d "$STATE" && "$(stat -c '%u:%a' "$STATE")" == 0:700 ]] || fail STATE_UNAVAILABLE
    printf '{"available":true,"topology":"namespaces-v1","helper_version":"network-lab-1"}\n'
    exit 0
fi
[[ -d "$STATE" && ! -L "$STATE" && "$(stat -c '%u:%a' "$STATE")" == 0:700 ]] || fail STATE_UNAVAILABLE
if [[ "$OP" == capabilities && $# == 1 ]]; then
    if [[ -d /sys/module/sch_netem ]]; then
        printf '{"available":true,"topology":"namespaces-v1","helper_version":"network-lab-1"}\n'
    else
        printf '{"available":false,"reason":"NETEM_KERNEL_MODULE_UNAVAILABLE","helper_version":"network-lab-1"}\n'
    fi
    exit 0
fi
[[ $# -ge 2 && "${2}" =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]] || fail INVALID_GROUP
readonly GROUP="$2"
readonly TOKEN="${GROUP//-/}"
readonly CLIENT="ngb-${TOKEN}-c" ROUTER="ngb-${TOKEN}-r" SERVER="ngb-${TOKEN}-s"
readonly OWN="$STATE/$TOKEN" RECORD="$STATE/$TOKEN/state.json"
readonly NETROOT="$BENCH/groups/$GROUP/network"
[[ "$OP" =~ ^(create|apply|status|close|server|curl|diagnose)$ ]] || fail INVALID_OPERATION
if [[ "$OP" == create ]]; then
    [[ $# == 2 && -d /sys/module/sch_netem ]] || fail NETEM_UNAVAILABLE
    exec 8>"$STATE/global.lock"
    flock -x 8
    [[ -z "$(find "$STATE" -mindepth 1 -maxdepth 1 -type d -print -quit)" ]] || fail EXPERIMENT_NETWORK_BUSY
    [[ ! -e "$OWN" ]] || fail OWNERSHIP_CONFLICT
    mkdir -- "$OWN"
    flock -u 8
    exec 8>&-
else
    [[ -d "$OWN" && ! -L "$OWN" && "$(stat -c '%u:%a' "$OWN")" == 0:700 ]] || fail GROUP_UNAVAILABLE
fi
exec 9>"$OWN/lock"
flock -x 9
if [[ "$OP" == create ]]; then
    for ns in "$CLIENT" "$ROUTER" "$SERVER"; do [[ ! -e "/run/netns/$ns" ]] || fail UNKNOWN_NAMESPACE_CONFLICT; done
    jq -n --arg group "$GROUP" '{group_id:$group,namespaces:[],preset:null,processes:[]}' > "$RECORD"
fi
[[ -f "$RECORD" && ! -L "$RECORD" && "$(stat -c '%u:%a' "$RECORD")" == 0:600 ]] || fail RECORD_UNAVAILABLE
[[ "$(jq -er '.group_id' "$RECORD")" == "$GROUP" ]] || fail RECORD_CONFLICT
verify_namespaces() {
    while IFS=$'\t' read -r name inode; do
        [[ "$name" == "$CLIENT" || "$name" == "$ROUTER" || "$name" == "$SERVER" ]] || fail UNKNOWN_NAMESPACE
        [[ -e "/run/netns/$name" && ! -L "/run/netns/$name" && "$(stat -Lc '%i' "/run/netns/$name")" == "$inode" ]] || fail NAMESPACE_IDENTITY_CHANGED
    done < <(jq -r '.namespaces[] | [.name,.inode] | @tsv' "$RECORD")
}
commit() { mv -- "$OWN/next.json" "$RECORD"; }
verify_namespaces
if [[ "$OP" == create ]]; then
    for ns in "$CLIENT" "$ROUTER" "$SERVER"; do
        ip netns add "$ns"
        inode="$(stat -Lc '%i' "/run/netns/$ns")"
        jq --arg name "$ns" --arg inode "$inode" '.namespaces += [{name:$name,inode:$inode}]' "$RECORD" > "$OWN/next.json"; commit
        ip -n "$ns" link set lo up
    done
    ip -n "$CLIENT" link add c0 type veth peer name r0 netns "$ROUTER"
    ip -n "$SERVER" link add s0 type veth peer name r1 netns "$ROUTER"
    ip -n "$CLIENT" addr add 10.231.0.1/30 dev c0
    ip -n "$ROUTER" addr add 10.231.0.2/30 dev r0
    ip -n "$ROUTER" addr add 10.231.0.5/30 dev r1
    ip -n "$SERVER" addr add 10.231.0.6/30 dev s0
    for spec in "$CLIENT:c0" "$ROUTER:r0" "$ROUTER:r1" "$SERVER:s0"; do
        ip -n "${spec%:*}" link set "${spec#*:}" mtu 1500 txqueuelen 1000 up
    done
    ip -n "$CLIENT" route add default via 10.231.0.2
    ip -n "$SERVER" route add default via 10.231.0.5
    ip netns exec "$ROUTER" /usr/sbin/sysctl -q -w net.ipv4.ip_forward=1
    printf '{"created":true,"group_id":"%s","topology":"namespaces-v1"}\n' "$GROUP"
    exit 0
fi
if [[ "$OP" != close ]]; then [[ "$(jq '.namespaces | length' "$RECORD")" == 3 ]] || fail INCOMPLETE_NAMESPACE_SET; fi
if [[ "$OP" == apply || "$OP" == diagnose ]]; then
    [[ $# == 3 && "$3" =~ ^(local|delay20|limited)$ ]] || fail INVALID_PRESET
    extra=()
    case "$3" in local) ;; delay20) extra=(delay 20ms) ;; limited) extra=(delay 50ms rate 10mbit loss 1%) ;; esac
    for dev in r0 r1; do ip netns exec "$ROUTER" /usr/sbin/tc qdisc replace dev "$dev" root handle 1: netem limit 1000 "${extra[@]}"; done
    jq --arg preset "$3" '.preset=$preset' "$RECORD" > "$OWN/next.json"; commit
    if [[ "$OP" == diagnose ]]; then
        ip netns exec "$CLIENT" /usr/bin/ping -n -c 3 -i 0.2 -w 10 10.231.0.6
        exit 0
    fi
fi
if [[ "$OP" == status || "$OP" == apply ]]; then
    [[ "$OP" != status || $# == 2 ]] || fail INVALID_ARGUMENTS
    queues="$(ip netns exec "$ROUTER" /usr/sbin/tc -j qdisc show)"
    jq --argjson queues "$queues" '. + {qdiscs:$queues,mtu:1500,queue_limit_packets:1000,topology:"namespaces-v1"}' "$RECORD"
    exit 0
fi
starttime() { awk '{sub(/^.*\) /, ""); print $20}' "/proc/$1/stat"; }
if [[ "$OP" == server || "$OP" == curl ]]; then
    [[ -d "$NETROOT" && ! -L "$NETROOT" && "$(stat -c '%u:%a' "$NETROOT")" == 1000:700 ]] || fail PRIVATE_NETWORK_ROOT_UNAVAILABLE
    if [[ "$OP" == server ]]; then
        [[ "$(jq '[.processes[] | select(.kind=="nginx")] | length' "$RECORD")" == 0 ]] || fail GATEWAY_ALREADY_REGISTERED
        [[ $# == 2 && -f "$NETROOT/nginx.conf" && ! -L "$NETROOT/nginx.conf" && "$(stat -c '%u:%a' "$NETROOT/nginx.conf")" == 1000:600 ]] || fail INVALID_GATEWAY_CONFIGURATION
        kind=nginx; target_ns="$SERVER"
    else
        [[ "$(jq '[.processes[] | select(.kind=="curl")] | length' "$RECORD")" -lt 1000 ]] || fail CALL_LIMIT_REACHED
        [[ $# == 4 && "$3" =~ ^[0-9a-f]{32}$ ]] || fail INVALID_CALL
        kind=curl; target_ns="$CLIENT"
        case "$4" in bench-ecdsa-x25519) port=22443; curve=X25519 ;; bench-ecdsa-x25519mlkem768) port=23443; curve=X25519MLKEM768 ;; bench-mldsa65-x25519) port=24443; curve=X25519 ;; bench-mldsa65-x25519mlkem768) port=25443; curve=X25519MLKEM768 ;; *) fail INVALID_PROFILE ;; esac
        call="$BENCH/transport/calls/$3"
        [[ -d "$call" && ! -L "$call" && "$(stat -c '%u:%a' "$call")" == 1000:700 ]] || fail INVALID_CALL_DIRECTORY
        for name in request.snapshot body.bin response.headers; do [[ -f "$call/$name" && ! -L "$call/$name" && "$(stat -c '%u:%a' "$call/$name")" == 1000:600 ]] || fail INVALID_CALL_FILE; done
    fi
    stamp="$(starttime "$$")"
    jq --argjson pid "$$" --arg start "$stamp" --arg kind "$kind" --arg ns "$target_ns" '.processes += [{pid:$pid,start_time:$start,kind:$kind,namespace:$ns}]' "$RECORD" > "$OWN/next.json"; commit
    flock -u 9
    exec 9>&-
    cd -- "$REPO"
    drop=(/usr/bin/setpriv --reuid=1000 --regid=1000 --init-groups --inh-caps=-all --ambient-caps=-all --bounding-set=-all --no-new-privs /usr/bin/env -i HOME=/home/xurq PATH=/usr/bin:/bin LANG=C.UTF-8 "OPENSSL_CONF=$PREFIX/ssl/oqs-provider.cnf" "OPENSSL_MODULES=$PREFIX/lib/ossl-modules")
    if [[ "$kind" == nginx ]]; then exec /usr/sbin/ip netns exec "$target_ns" "${drop[@]}" "$PREFIX/nginx/sbin/nginx" -p "$NETROOT/" -c "$NETROOT/nginx.conf"; fi
    stats='{"http_code":"%{http_code}","http_version":"%{http_version}","time_namelookup":"%{time_namelookup}","time_connect":"%{time_connect}","time_appconnect":"%{time_appconnect}","time_starttransfer":"%{time_starttransfer}","time_total":"%{time_total}","size_upload":"%{size_upload}","size_download":"%{size_download}","num_connects":"%{num_connects}"}\n'
    exec /usr/sbin/ip netns exec "$target_ns" "${drop[@]}" "$PREFIX/bin/curl" --disable --silent --show-error --proto '=https' --http1.1 --tlsv1.3 --tls-max 1.3 --curves "$curve" --tls13-ciphers TLS_AES_128_GCM_SHA256 --resolve "localhost:$port:10.231.0.6" --cacert "$DATA/tls-base/ca.pem" --noproxy '*' --proxy '' --max-redirs 0 --connect-timeout 10 --max-time 120 --max-filesize 16777216 --header 'Content-Type: application/json' --header 'Expect:' --header "@$DATA/tls-payments/credentials/client.headers" --data-binary "@$call/request.snapshot" --output "$call/body.bin" --dump-header "$call/response.headers" --write-out "$stats" "https://localhost:$port/api/pqc/v1/bench-receiver/packets"
fi
if [[ "$OP" == close && $# == 2 ]]; then
    exec 8>"$STATE/global.lock"
    flock -x 8
    # No signals: the ordinary owner must first reap each registered child.
    while read -r ns; do [[ -z "$(ip netns pids "$ns")" ]] || fail NAMESPACE_STILL_HAS_PROCESSES; done < <(jq -r '.namespaces[].name' "$RECORD")
    while read -r ns; do ip netns del "$ns"; done < <(jq -r '.namespaces | reverse | .[].name' "$RECORD")
    rm -- "$RECORD" "$OWN/lock"
    rmdir -- "$OWN"
    printf '{"closed":true,"group_id":"%s"}\n' "$GROUP"
    exit 0
fi
fail INVALID_ARGUMENTS
