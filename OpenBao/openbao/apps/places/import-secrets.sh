#!/usr/bin/env bash
# Import places secrets from the app's .env files into OpenBao KV v2.
#
# Structure (one sub-secret per source system):
#   secret/places/<env>/app                { app_origin, session_secret }
#   secret/places/<env>/pocketid/client_u2m { client_id, client_secret, issuer }
#   secret/places/<env>/google             { api_key }
#   secret/places/<env>/github-app         { app_id, private_key, installation_id, repo }
#
# Sources (override via env vars if your worktree moves):
#   DEV_ENV:     ~/Documents/selfhosted-deployments/Places/.env.dev
#   PREPROD_ENV: ~/Documents/selfhosted-deployments/Places/.env.preprod
#   PROD_ENV:    ~/Documents/selfhosted-deployments/Places/.env
#
# Usage: export BAO_TOKEN=<admin token>; ./openbao/apps/places/import-secrets.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/../../lib.sh"

DEV_ENV="${DEV_ENV:-$HOME/Documents/selfhosted-deployments/Places/.env.dev}"
PREPROD_ENV="${PREPROD_ENV:-$HOME/Documents/selfhosted-deployments/Places/.env.preprod}"
PROD_ENV="${PROD_ENV:-$HOME/Documents/selfhosted-deployments/Places/.env}"

T="$(mktemp -d)"; chmod 700 "$T"; trap 'rm -rf "$T"' EXIT

import_env() { # import_env <env> <env-file>
  local env="$1" src="$2"
  [ -f "$src" ] || { echo "skip places/$env ($src missing)"; return 0; }
  echo "==> places/$env from $(basename "$src")"
  python3 - "$src" "$T" "$env" <<'EOF'
import json, os, re, sys
src, t, env = sys.argv[1], sys.argv[2], sys.argv[3]
text = open(src).read()
def val(key):
    m = re.search(rf'^{key}=(.*)$', text, re.M)
    if not m:
        return None
    v = m.group(1).strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in '"\'':
        v = v[1:-1]
    return v or None
MAP = {
    "app":        {"app_origin": "APP_ORIGIN", "session_secret": "SESSION_SECRET"},
    "pocketid/client_u2m": {"client_id": "OIDC_CLIENT_ID", "client_secret": "OIDC_CLIENT_SECRET", "issuer": "OIDC_ISSUER"},
    "google":     {"api_key": "GOOGLE_PLACES_KEY"},
    "github-app": {"app_id": "FEEDBACK_GITHUB_APP_ID", "private_key": "FEEDBACK_GITHUB_PRIVATE_KEY",
                   "installation_id": "FEEDBACK_GITHUB_INSTALLATION_ID", "repo": "FEEDBACK_GITHUB_REPO"},
}
for sub, fields in MAP.items():
    out = {field: val(key) for field, key in fields.items()}
    out = {k: v for k, v in out.items() if v is not None}
    if out:
        json.dump(out, open(os.path.join(t, f"{env}--{sub.replace('/', '__')}.json"), "w"))
        print(f"  prepared places/{env}/{sub}: {sorted(out)}")
EOF
  for sub in app pocketid/client_u2m google github-app; do
    f="$T/$env--${sub//\//__}.json"
    [ -s "$f" ] || continue
    chmod 644 "$f"; docker cp "$f" "openbao:/tmp/p" >/dev/null
    bao kv put "secret/places/$env/$sub" @/tmp/p >/dev/null
    docker exec -u 0 openbao rm -f /tmp/p >/dev/null
    docker exec -i -e BAO_TOKEN="$BAO_TOKEN" openbao sh -c \
      "echo '{\"custom_metadata\":{\"owner\":\"yann\",\"app\":\"places\",\"env\":\"$env\",\"source\":\"$sub\"}}' | bao write secret/metadata/places/$env/$sub -" >/dev/null
    echo "  wrote places/$env/$sub"
  done
}

import_env dev     "$DEV_ENV"
import_env preprod "$PREPROD_ENV"
import_env prod    "$PROD_ENV"

echo "==> verify (field inventory, secret values hidden)"
for env in dev preprod prod; do
  for sub in app pocketid/client_u2m google github-app; do
    fields="$(bao kv get -format=json "secret/places/$env/$sub" 2>/dev/null | python3 -c "import sys,json; print(', '.join(sorted(json.load(sys.stdin)['data']['data'])))" 2>/dev/null || true)"
    [ -n "$fields" ] && echo "  places/$env/$sub: $fields"
  done
done
echo "OK — places secrets imported."
