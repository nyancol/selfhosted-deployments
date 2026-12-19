#!/usr/bin/env bash
# Import tooling secrets into OpenBao KV v2.
#
# Structure (one sub-secret per source system):
#   secret/tooling/stitch    { access_token, project_id }
#   secret/tooling/orca-bots { token }                (TODO: value not on disk yet)
#
# Sources (override via env vars if your worktree moves):
#   STITCH_ENV: ~/Documents/1001-restaurants/.env
#
# Usage: export BAO_TOKEN=<admin token>; ./openbao/apps/tooling/import-secrets.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/../../lib.sh"

STITCH_ENV="${STITCH_ENV:-$HOME/Documents/1001-restaurants/.env}"

T="$(mktemp -d)"; chmod 700 "$T"; trap 'rm -rf "$T"' EXIT

# --- stitch (from 1001-restaurants tooling env) ---
if [ -f "$STITCH_ENV" ]; then
  echo "==> tooling/stitch from $(basename "$STITCH_ENV")"
  python3 - "$STITCH_ENV" "$T/stitch.json" <<'EOF'
import json, re, sys
text = open(sys.argv[1]).read()
def val(key):
    m = re.search(rf'^{key}=(.*)$', text, re.M)
    v = m.group(1).strip() if m else ""
    if len(v) >= 2 and v[0] == v[-1] and v[0] in '"\'':
        v = v[1:-1]
    return v or None
out = {"access_token": val("STITCH_ACCESS_TOKEN"), "project_id": val("GOOGLE_CLOUD_PROJECT")}
out = {k: v for k, v in out.items() if v is not None}
if not out:
    raise SystemExit("no stitch values found")
json.dump(out, open(sys.argv[2], "w"))
print(f"  prepared: {sorted(out)}")
EOF
  chmod 644 "$T/stitch.json"; docker cp "$T/stitch.json" openbao:/tmp/p >/dev/null
  bao kv put secret/tooling/stitch @/tmp/p >/dev/null
  docker exec -u 0 openbao rm -f /tmp/p >/dev/null
  docker exec -i -e BAO_TOKEN="$BAO_TOKEN" openbao sh -c \
    "echo '{\"custom_metadata\":{\"owner\":\"yann\",\"app\":\"tooling\",\"source\":\"stitch\"}}' | bao write secret/metadata/tooling/stitch -" >/dev/null
  echo "  wrote tooling/stitch"
else
  echo "skip tooling/stitch ($STITCH_ENV missing)"
fi

echo "==> verify"
bao kv get -format=json secret/tooling/stitch 2>/dev/null \
  | python3 -c "import sys,json; d=json.load(sys.stdin)['data']['data']; print('  tooling/stitch:', ', '.join(f'{k}={\"<secret:%d chars>\" % len(v) if k==\"access_token\" else v}' for k, v in sorted(d.items())))"
echo "OK — tooling secrets imported."
