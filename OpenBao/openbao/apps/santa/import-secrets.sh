#!/usr/bin/env bash
# Import santa secrets from the app's .env files into OpenBao KV v2.
#
# Structure (one sub-secret per source system):
#   secret/santa/<env>/app        { app_origin }
#   secret/santa/<env>/pocketid/client_u2m  { client_id, client_secret, issuer }
#   secret/santa/<env>/resend     { api_key, smtp_user, smtp_from }
#   secret/santa/<env>/github-app { app_id, private_key, installation_id, repo }
#   secret/santa/<env>/brick      { client_id, client_secret, api_url, api_resource }
#
# Sources (override via env vars if your worktree moves):
#   DEV_ENV:     ~/Documents/secret-santa/.env.dev
#   PREPROD_ENV: ~/Documents/secret-santa/.env.preprod
#   PROD_ENV:    ~/Documents/selfhosted-deployments/Secret_Santa/.env
#
# Usage: export BAO_TOKEN=<admin token>; ./openbao/apps/santa/import-secrets.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/../../lib.sh"

DEV_ENV="${DEV_ENV:-$HOME/Documents/secret-santa/.env.dev}"
PREPROD_ENV="${PREPROD_ENV:-$HOME/Documents/secret-santa/.env.preprod}"
PROD_ENV="${PROD_ENV:-$HOME/Documents/selfhosted-deployments/Secret_Santa/.env}"

T="$(mktemp -d)"; chmod 700 "$T"; trap 'rm -rf "$T"' EXIT

import_env() { # import_env <env> <env-file>
  local env="$1" src="$2"
  [ -f "$src" ] || { echo "skip santa/$env ($src missing)"; return 0; }
  echo "==> santa/$env from $(basename "$src")"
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
    "resend":     {"api_key": "SMTP_PASS", "smtp_user": "SMTP_USER", "smtp_from": "SMTP_FROM",
                   "smtp_host": "SMTP_HOST", "smtp_port": "SMTP_PORT", "smtp_secure": "SMTP_SECURE"},
    "github-app": {"app_id": "FEEDBACK_GITHUB_APP_ID", "private_key": "FEEDBACK_GITHUB_PRIVATE_KEY",
                   "installation_id": "FEEDBACK_GITHUB_INSTALLATION_ID", "repo": "FEEDBACK_GITHUB_REPO"},
    "pocketid/brique_user": {"client_id": "BRICK_CLIENT_ID", "client_secret": "BRICK_CLIENT_SECRET",
                   "issuer": "OIDC_ISSUER", "api_url": "BRICK_API_URL", "api_resource": "BRICK_API_RESOURCE"},
}
for sub, fields in MAP.items():
    out = {field: val(key) for field, key in fields.items()}
    out = {k: v for k, v in out.items() if v is not None}
    if out:
        json.dump(out, open(os.path.join(t, f"{env}--{sub.replace('/', '__')}.json"), "w"))
        print(f"  prepared santa/{env}/{sub}: {sorted(out)}")
EOF
  for sub in app pocketid/client_u2m resend github-app pocketid/brique_user; do
    f="$T/$env--${sub//\//__}.json"
    [ -s "$f" ] || continue
    chmod 644 "$f"; docker cp "$f" "openbao:/tmp/p" >/dev/null
    bao kv put "secret/santa/$env/$sub" @/tmp/p >/dev/null
    docker exec -u 0 openbao rm -f /tmp/p >/dev/null
    docker exec -i -e BAO_TOKEN="$BAO_TOKEN" openbao sh -c \
      "echo '{\"custom_metadata\":{\"owner\":\"yann\",\"app\":\"santa\",\"env\":\"$env\",\"source\":\"$sub\"}}' | bao write secret/metadata/santa/$env/$sub -" >/dev/null
    echo "  wrote santa/$env/$sub"
  done
}

import_env dev     "$DEV_ENV"
import_env preprod "$PREPROD_ENV"
import_env prod    "$PROD_ENV"

echo "==> verify (field inventory, secret values hidden)"
for env in dev preprod prod; do
  for sub in app pocketid/client_u2m resend github-app pocketid/brique_user; do
    fields="$(bao kv get -format=json "secret/santa/$env/$sub" 2>/dev/null | python3 -c "import sys,json; print(', '.join(sorted(json.load(sys.stdin)['data']['data'])))" 2>/dev/null || true)"
    [ -n "$fields" ] && echo "  santa/$env/$sub: $fields"
  done
done
echo "OK — santa secrets imported."
