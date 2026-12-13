#!/bin/sh
# Home-network path from Core-A to the densityrouter panel.
# The panel stays on ws0 at localhost:8941. ssh -R listens only on Core-A
# loopback. GatewayPorts stays no. ExitOnForwardFailure is yes.
# No login on this path. Put a login back on before any wider exposure.
# Turn the tunnel off with the one command in OFF_COMMAND.
set -eu

RUNTIME="${XDG_RUNTIME_DIR:-/tmp}"
SOCK="$RUNTIME/densityrouter-panel-core-a.sock"

SSH_TARGET=core-a-vlan
GATEWAY_PORTS=no
EXIT_ON_FORWARD_FAILURE=yes
REMOTE_FORWARD=127.0.0.1:8941:127.0.0.1:8941
OFF_COMMAND="scripts/panel-core-a-tunnel.sh off"
UNIT=densityrouter-panel-core-a.service

off() {
    if systemctl --user show -p LoadState --value "$UNIT" 2>/dev/null | grep -qx loaded; then
        systemctl --user stop "$UNIT" >/dev/null 2>&1 || true
    fi
    if [ -S "$SOCK" ]; then
        ssh -S "$SOCK" -O exit "$SSH_TARGET" >/dev/null 2>&1 || true
    fi
    rm -f "$SOCK"
}

on() {
    if [ "${DENSITYROUTER_TUNNEL_FOREGROUND:-}" != 1 ]; then
        if [ -S "$SOCK" ] && ssh -S "$SOCK" -O check "$SSH_TARGET" >/dev/null 2>&1; then
            echo "panel home access is already on"
            return 0
        fi
    elif [ -S "$SOCK" ]; then
        ssh -S "$SOCK" -O exit "$SSH_TARGET" >/dev/null 2>&1 || true
    fi
    rm -f "$SOCK"
    # Do not enable ClearAllForwardings. On this OpenSSH it clears the -R too.
    set -- \
        -N -M \
        -S "$SOCK" \
        -o "ExitOnForwardFailure=${EXIT_ON_FORWARD_FAILURE}" \
        -o "GatewayPorts=${GATEWAY_PORTS}" \
        -o BatchMode=yes \
        -o ConnectTimeout=15 \
        -o ServerAliveInterval=30 \
        -o ServerAliveCountMax=3 \
        -R "$REMOTE_FORWARD" \
        "$SSH_TARGET"
    if [ "${DENSITYROUTER_TUNNEL_FOREGROUND:-}" = 1 ]; then
        exec ssh "$@"
    fi
    ssh -f "$@"
    echo "panel home access is on"
}

case "${1:-}" in
    off) off ;;
    on) on ;;
    *)
        echo "usage: scripts/panel-core-a-tunnel.sh on|off" >&2
        exit 2
        ;;
esac
