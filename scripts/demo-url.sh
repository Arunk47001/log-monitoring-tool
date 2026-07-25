#!/usr/bin/env bash
# Prints the public Cloudflare quick-tunnel URL for the Grafana demo.
#
# Start the tunnel first:
#     docker compose --profile demo up -d
# then run this script. The URL changes every time cloudflared restarts.

set -euo pipefail

cd "$(dirname "$0")/.."

TIMEOUT="${1:-60}"

if ! docker compose ps --status running --services 2>/dev/null | grep -qx cloudflared; then
    echo "The 'cloudflared' container is not running."
    echo "Start it with:  docker compose --profile demo up -d"
    exit 1
fi

echo "Waiting for the Cloudflare tunnel..."
deadline=$(( $(date +%s) + TIMEOUT ))
url=""

while [ "$(date +%s)" -lt "$deadline" ]; do
    url=$(docker compose logs cloudflared 2>&1 \
          | grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' \
          | head -1 || true)
    [ -n "$url" ] && break
    sleep 0.75
done

if [ -z "$url" ]; then
    echo "No tunnel URL found after ${TIMEOUT} seconds."
    echo "Check the logs with:  docker compose logs cloudflared"
    exit 1
fi

echo
echo "  Public Grafana URL:  $url"
echo
echo "  Anyone with this link can view the dashboards without logging in."
echo "  Close it with:  docker compose --profile demo rm -sf cloudflared"
echo
