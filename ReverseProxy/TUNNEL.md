# Cloudflare tunnel — operations (ReverseProxy)

Current-state operations doc for the Cloudflare tunnel in front of the
ReverseProxy stack. Everything here is present tense: how the tunnel runs
and how to operate it.

## How it works

The `cloudflared` container runs locally-managed: it reads its ingress from
`/etc/cloudflared/config.yml`, which compose mounts read-only from
`./cloudflared` in this git repository. The tunnel credentials JSON is
mounted read-only from the host state dir at the path `config.yml`
references.

`ReverseProxy/cloudflared/config.yml` is therefore the runtime ingress
config and the source of truth for the tunnel. The Cloudflare dashboard is
not consulted for ingress — do not edit Public Hostnames there. Route
changes are made in git (next section).

## Changing a route

1. PR to `ReverseProxy/cloudflared/config.yml`:
   - the `http_status:404` catch-all stays **LAST** in the `ingress:` list;
   - every service targets a Caddy site port from `ReverseProxy/Caddyfile`;
   - the validate workflow (`.github/workflows/cloudflared-config-validate.yml`,
     running `.github/ci/cloudflared/validate_config.py`) checks both rules.
2. Merge the PR.
3. Arcane gitops sync of the ReverseProxy project + redeploy (the standard
   flow).

A **new** hostname additionally needs a one-time proxied CNAME
`<hostname>` → `7ed7f3d1-2aa3-43ee-81d1-99ebcb71716e.cfargotunnel.com` in
the Cloudflare DNS dashboard — the only DNS step.

## Routes

| # | hostname | Caddy port | app behind it |
|---|----------|-----------|---------------|
| 1 | photos.patates.club | 8080 | immich-server:2283 |
| 2 | pocketid.patates.club | 8081 | pocket-id:1411 |
| 3 | arcane.patates.club | 8082 | arcane:3552 |
| 4 | vw.patates.club | 8084 | vaultwarden:80 |
| 5 | backup.patates.club | 8086 | zerobyte:4096 |
| 6 | budget.patates.club | 8085 | actual_server:5006 |
| 7 | brique.patates.club | 8090 | brick-tracker:5000 |
| 8 | timeline.patates.club | 8087 | dawarich_app:3000 |
| 9 | places-staging.patates.club | 8092 | places-staging:5173 |
| 10 | places.patates.club | 8093 | places:5173 |
| 11 | santa-staging.patates.club | 8094 | santa-staging:3000 |
| 12 | santa.patates.club | 8095 | santa:3000 |
| 13 | brique-staging.patates.club | 8089 | brick-tracker-preprod:5173 |
| — | (any other hostname) | — | `http_status:404` catch-all, LAST |

## Credentials

`CLOUDFLARED_STATE` (default
`/home/yann/Documents/selfhosted-deployments-state/ReverseProxy`) holds the
tunnel credentials JSON
`7ed7f3d1-2aa3-43ee-81d1-99ebcb71716e.json`. The state dir stays **outside**
the synced tree so an Arcane gitops sync can never wipe it — same pattern as
the OpenBao state dir. Compose mounts the single file read-only into the
container at `/etc/cloudflared/7ed7f3d1-2aa3-43ee-81d1-99ebcb71716e.json`,
the exact path `config.yml` references. The file is gitignored via
`ReverseProxy/cloudflared/*.json` — never commit it, never print it.

**The credentials file must be readable by the container user.** The
cloudflared image runs as uid 65532, so the file is kept at mode `0600`
AND that uid is granted read access — one of:

- file owned by root:
  `chown 65532:65532 <file>`
- file owned by a non-root user:
  `setfacl -m u:65532:r <file>` plus `setfacl -m u:65532:x <state-dir>`
  (the dir needs the traverse grant so uid 65532 can reach the file)

Never make the file world-readable.

## Recovering the credentials file

If the credentials file is lost, regenerate it from
`CLOUDFLARE_TUNNEL_TOKEN`, which is kept in the live `.env` exactly for
this. The token is the base64 of `{"a","t","s"}`; the credentials file
carries the same values under the names `AccountTag`, `TunnelID`,
`TunnelSecret`. Run from the live stack dir, never echoing the token or
the file:

```sh
set -euo pipefail
# shellcheck disable=SC1091
source .env   # provides CLOUDFLARE_TUNNEL_TOKEN and CLOUDFLARED_STATE
umask 077
STATE="${CLOUDFLARED_STATE:-/home/yann/Documents/selfhosted-deployments-state/ReverseProxy}"
FILE="$STATE/7ed7f3d1-2aa3-43ee-81d1-99ebcb71716e.json"
printf '%s' "$CLOUDFLARE_TUNNEL_TOKEN" \
  | base64 -d \
  | jq '{AccountTag:.a, TunnelID:.t, TunnelSecret:.s}' > "$FILE"
chmod 600 "$FILE"
# Grant the container user (uid 65532) read — one of:
chown 65532:65532 "$FILE"                       # root-owned file
# setfacl -m u:65532:r "$FILE"                  # non-root owner, plus:
# setfacl -m u:65532:x "$STATE"
# Sanity check — prints only the tunnel id, never the secret material;
# it must print 7ed7f3d1-2aa3-43ee-81d1-99ebcb71716e:
jq -r '.TunnelID' "$FILE"
```

If the printed id does not match the tunnel id in `config.yml`, stop and
sort that out before restarting the container.

## Verification after a redeploy

After any Arcane gitops sync + redeploy of ReverseProxy:

1. `docker logs reverse_proxy_cloudflared` must show
   `Updated to new configuration` listing the full ingress.
2. Curl every hostname:

```sh
for h in photos pocketid arcane vw backup budget brique timeline \
         places-staging places santa-staging santa brique-staging; do
  printf '%-30s %s\n' "$h.patates.club" \
    "$(curl -s -o /dev/null -w '%{http_code}' "https://$h.patates.club")"
done
```

Reading the codes: a 502 means the app behind the route is down, not the
tunnel; a 530 means the cloudflared connector itself is down; a 404 on a
known hostname means the ingress rule is missing or misordered in
`config.yml`.

## Troubleshooting

- **Crash-loop with `couldn't read tunnel credentials ... permission
  denied`** — the credentials file is not readable by uid 65532. Apply the
  grant from [Credentials](#credentials) above; the container recovers on
  the next restart.
- **Config rejected at start** — run the validator locally and fix
  `config.yml`:

  ```sh
  python3 .github/ci/cloudflared/validate_config.py \
    --config ReverseProxy/cloudflared/config.yml \
    --caddyfile ReverseProxy/Caddyfile
  ```
