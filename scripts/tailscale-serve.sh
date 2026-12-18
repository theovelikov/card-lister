#!/bin/bash
# Expose the app to your own devices (phone) over Tailscale — tailnet only.
#
# The backend keeps binding 127.0.0.1; tailscaled terminates TLS on port 8443
# and proxies into it, so nothing is ever published to the LAN or the internet.
# Port 8443 rather than 443 because 443 on this node is already serving a
# different app, and a path prefix would break the SPA's absolute asset paths.
#
# Config persists in tailscaled state across reboots, so `on` is one-time setup
# rather than something to run alongside ./start.sh.
#
#   ./scripts/tailscale-serve.sh on|off|status

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT=8443
TARGET="http://127.0.0.1:8000"

# The Homebrew `tailscale` shim aborts on macOS ("BundleIdentifiers.swift:47:
# Fatal error"), so prefer the binary inside the app bundle.
find_tailscale() {
    local bundled="/Applications/Tailscale.app/Contents/MacOS/Tailscale"
    if [ -x "$bundled" ]; then
        echo "$bundled"
        return
    fi
    if command -v tailscale >/dev/null 2>&1; then
        command -v tailscale
        return
    fi
    echo "error: no tailscale binary found (looked in $bundled and \$PATH)" >&2
    exit 1
}

TS="$(find_tailscale)"
HOSTNAME_TS="$("$TS" status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')"
URL="https://${HOSTNAME_TS}:${PORT}"

# Serve injects Tailscale-User-* identity headers; Funnel does not, and the
# backend guard refuses tailnet-host requests without them. Fail loudly anyway
# rather than let a Funnel'd port sit there looking fine.
assert_funnel_off() {
    if "$TS" serve status --json |
        python3 -c "import json,sys; sys.exit(0 if any(k.endswith(':${PORT}') for k in (json.load(sys.stdin).get('AllowFunnel') or {})) else 1)"; then
        echo "ERROR: Funnel is enabled on port ${PORT} — that is the public internet." >&2
        echo "       Disable it with: $TS funnel --https=${PORT} off" >&2
        exit 1
    fi
}

case "${1:-}" in
on)
    echo "==> Building frontend (the phone is served the built SPA, not the Vite dev server)..."
    (cd "$REPO_DIR/frontend" && npm run build)

    echo "==> Enabling tailnet-only serve on port ${PORT}..."
    "$TS" serve --bg --https="$PORT" "$TARGET"

    assert_funnel_off

    echo ""
    echo "=================================================="
    echo " ${URL}"
    echo " Reachable only from devices signed in to your tailnet."
    echo " Start the backend with ./start.sh (it stays on 127.0.0.1)."
    echo " Frontend changes need another 'npm run build' to reach the phone."
    echo "=================================================="
    ;;
off)
    "$TS" serve --https="$PORT" off
    echo "Tailnet serve on port ${PORT} disabled."
    ;;
status)
    "$TS" serve status
    ;;
*)
    echo "usage: $(basename "$0") on|off|status" >&2
    exit 1
    ;;
esac
