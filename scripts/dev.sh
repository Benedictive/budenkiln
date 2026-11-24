#!/bin/bash
# Run an isolated mock controller and Django; clean up both process groups.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
for command in budenkiln-manage budenkiln-controller setsid; do
    command -v "$command" >/dev/null || { echo "Activate the development venv and install -e . first." >&2; exit 1; }
done
runtime=$(mktemp -d "${TMPDIR:-/tmp}/budenkiln-dev.XXXXXXXX")
controller=
web=
cleanup() {
    trap - EXIT INT TERM
    for pid in "$web" "$controller"; do
        if [[ -n $pid ]]; then kill -TERM -- "-$pid" 2>/dev/null || true; fi
    done
    wait 2>/dev/null || true
    rm -rf -- "$runtime"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
export DJANGO_SETTINGS_MODULE=budenkiln.config.settings.development
export BUDENKILN_HARDWARE=mock
export BUDENKILN_RPC_ENDPOINT="ipc://$runtime/controller.sock"
export BUDENKILN_CONTROLLER_LOCK="$runtime/controller.lock"
# An inherited production environment must not point this mock UI at real state.
unset BUDENKILN_DATABASE
if [[ -n ${BUDENKILN_DEV_DATABASE:-} ]]; then
    export BUDENKILN_DATABASE="$BUDENKILN_DEV_DATABASE"
fi
budenkiln-manage migrate --noinput
setsid budenkiln-controller &
controller=$!
setsid budenkiln-manage runserver "${BUDENKILN_DEV_BIND:-0.0.0.0:8000}" &
web=$!
wait -n "$controller" "$web"
