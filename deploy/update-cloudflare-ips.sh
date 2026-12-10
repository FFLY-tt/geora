#!/usr/bin/env bash
# Rewrite deploy/cloudflare_ips.caddy from the ranges Cloudflare publishes. Run on your Mac, look at the diff, commit it.
set -euo pipefail
cd "$(dirname "$0")"
v4=$(curl -fsS --max-time 20 https://www.cloudflare.com/ips-v4)
v6=$(curl -fsS --max-time 20 https://www.cloudflare.com/ips-v6)
ranges=$(printf '%s\n%s\n' "$v4" "$v6" | grep -E '^[0-9a-fA-F:.]+/[0-9]+$' | tr '\n' ' ')
[ -n "$ranges" ] || { echo "No ranges came back. Nothing was changed." >&2; exit 1; }
{
  grep '^#' cloudflare_ips.caddy
  echo "trusted_proxies static ${ranges% }"
} > cloudflare_ips.caddy.new
mv cloudflare_ips.caddy.new cloudflare_ips.caddy
echo "Done. Run: git diff deploy/cloudflare_ips.caddy"
