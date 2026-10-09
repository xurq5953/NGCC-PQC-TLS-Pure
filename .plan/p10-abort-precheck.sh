#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
ROOT=/mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS
RUNNER=1240967
GATE=1241810
PYTHON=/home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c/framework/python/cpython-3.12.15-linux-x86_64-gnu/bin/python3.12
MARKER=/home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c/tls-payments/p10-active-profile.json
[[ ! -e "$MARKER" && ! -L "$MARKER" ]]
[[ ! -e "$ROOT/.plan/evidence/raw/P10/20261003T161536-8236e8d2f8b4/P10-G01.json" ]]
[[ "$(stat -c %u /proc/$RUNNER)" == 1000 && "$(stat -c %u /proc/$GATE)" == 1000 ]]
[[ "$(readlink /proc/$RUNNER/cwd)" == "$ROOT" ]]
runner_command="$(tr '\0' ' ' </proc/$RUNNER/cmdline)"
gate_command="$(tr '\0' ' ' </proc/$GATE/cmdline)"
[[ "$runner_command" == "$PYTHON -u -B tools/planctl.py verify P10 " ]]
[[ "$gate_command" == "$ROOT/.runtime/tools/just --justfile $ROOT/deploy/phase1/Justfile gate P10-G01 " ]]
[[ "$(ps -p "$GATE" -o ppid= | tr -d ' ')" == "$RUNNER" ]]
[[ "$(ps -p "$GATE" -o pgid= | tr -d ' ')" == "$GATE" ]]
runner_start="$(awk '{print $22}' /proc/$RUNNER/stat)"
gate_start="$(awk '{print $22}' /proc/$GATE/stat)"
kill -STOP "$RUNNER"
trap 'kill -CONT "$RUNNER" 2>/dev/null || true' EXIT
[[ "$(tr '\0' ' ' </proc/$GATE/cmdline)" == "$gate_command" ]]
[[ "$(awk '{print $22}' /proc/$RUNNER/stat)" == "$runner_start" ]]
[[ "$(awk '{print $22}' /proc/$GATE/stat)" == "$gate_start" ]]
[[ ! -e "$MARKER" && ! -L "$MARKER" ]]
jq -n --arg runner_start "$runner_start" --arg gate_start "$gate_start" '{status:"ABORTED_PRECHECK_FOR_SOURCE_CLOSURE_FIX",formal_pass:false,runner_pid:1240967,gate_pid:1241810,runner_start:$runner_start,gate_start:$gate_start,gate:"P10-G01",services_started:false,reason:"Missing existing deploy/pqfin-tls source in public inventory"}' >"$ROOT/.plan/reviews/P10-precheck-abort.json"
kill -TERM -- -"$GATE"
kill -TERM "$RUNNER"
kill -CONT "$RUNNER"
trap - EXIT
printf 'Stopped exact owned P10 G01 precheck; no release services were started.\n'
