# Cloudflare tunnel as code — migration runbook

Status: **proposed, not live.** This runbook is written for the owner (the
only person who runs syncs/redeploys). Nothing in it has been executed.

## Why

`ReverseProxy/docker-compose.yml` used to run cloudflared with
`--token ${CLOUDFLARE_TUNNEL_TOKEN}`. With `--token` present the tunnel is
**remotely managed** from the Cloudflare Zero Trust dashboard and the mounted
`config.yml` is **ignored** — so the git file was stale drift, not runtime
config (e.g. it mapped `backup.patates.club` to the ActualBudget port and
`brique.patates.club` to a Caddy port with no site behind it).

This change converts the tunnel to **locally managed**:

- the `--token` flag is dropped, so cloudflared now reads
  `/etc/cloudflared/config.yml` (mounted from `./cloudflared` in git);
- the tunnel credentials JSON lives **outside** the synced tree, mounted
  read-only into the container at the exact path `config.yml` references;
- rollout is the standard Arcane gitops sync + ReverseProxy project
  redeploy. No Cloudflare API, no deploy CI.

## Source of truth

After the switch, **this git file (`ReverseProxy/cloudflared/config.yml`) is
the runtime ingress config**. The Cloudflare dashboard Public Hostnames page
stops being the source of truth: it is no longer read by cloudflared, its
entries freeze as a stale snapshot, and edits there no longer do anything.
Route changes are made by PRs to `config.yml` + gitops sync + redeploy.
**Keep the old dashboard config untouched** until local mode is verified —
it is the rollback.

## State dir

`CLOUDFLARED_STATE` (default
`/home/yann/Documents/selfhosted-deployments-state/ReverseProxy`) holds the
tunnel credentials JSON
`7ed7f3d1-2aa3-43ee-81d1-99ebcb71716e.json`. It must stay **outside** the
synced tree so an Arcane gitops sync can never wipe it — same pattern as the
OpenBao state dir. Compose mounts the single file read-only into the
container at `/etc/cloudflared/7ed7f3d1-2aa3-43ee-81d1-99ebcb71716e.json`,
the path `config.yml` already references. The file is gitignored
(`ReverseProxy/cloudflared/*.json` at the repo root) — never commit it, never
print it, never paste its contents anywhere.

## Migration sequence (owner executes)

Run from the live stack dir `/home/yann/Documents/selfhosted-deployments/ReverseProxy`.
Never touch containers from the git checkout; deploys happen only via Arcane.

1. **Create the state dir** (idempotent):

   ```sh
   mkdir -p "${CLOUDFLARED_STATE:-/home/yann/Documents/selfhosted-deployments-state/ReverseProxy}"
   ```

2. **Decode the existing token into the credentials JSON** (mode 0600).
   The token is the base64 of `{"a","t","s"}`; the credentials file needs the
   same values under the names `AccountTag`, `TunnelID`, `TunnelSecret`.
   Generic form — run it with the live `.env` sourced, never echo the token
   or the file:

   ```sh
   set -euo pipefail
   # shellcheck disable=SC1091
   source .env   # provides CLOUDFLARE_TUNNEL_TOKEN (and CLOUDFLARED_STATE once added)
   umask 077
   STATE="${CLOUDFLARED_STATE:-/home/yann/Documents/selfhosted-deployments-state/ReverseProxy}"
   printf '%s' "$CLOUDFLARE_TUNNEL_TOKEN" \
     | base64 -d \
     | jq '{AccountTag:.a, TunnelID:.t, TunnelSecret:.s}' \
     > "$STATE/7ed7f3d1-2aa3-43ee-81d1-99ebcb71716e.json"
   chmod 600 "$STATE/7ed7f3d1-2aa3-43ee-81d1-99ebcb71716e.json"
   # Sanity check — prints only the tunnel id, never the secrets:
   jq -r '.TunnelID' "$STATE/7ed7f3d1-2aa3-43ee-81d1-99ebcb71716e.json"
   # must print: 7ed7f3d1-2aa3-43ee-81d1-99ebcb71716e
   ```

   If the printed id does not match, stop — do not proceed.

3. **Add `CLOUDFLARED_STATE` to the live `.env`** (see `.env.sample` for the
   canonical block). Keep `CLOUDFLARE_TUNNEL_TOKEN` in the live `.env`: it is
   no longer consumed by compose, but it is the recovery/decode source if the
   credentials file is ever lost.

4. **One-time DNS prerequisites in the Cloudflare dashboard** (independent of
   the switch, can be done before or after): in local mode cloudflared does
   **not** auto-create DNS routes. Each new hostname needs a one-time
   **proxied CNAME** to
   `7ed7f3d1-2aa3-43ee-81d1-99ebcb71716e.cfargotunnel.com`:

   - `brique-staging.patates.club`
   - `places.patates.club`
   - `places-staging.patates.club`
   - `santa.patates.club`
   - `santa-staging.patates.club`

   `brique.patates.club` already has its CNAME — do not recreate it.

5. **Arcane gitops sync of the ReverseProxy project**, then **redeploy** (the
   standard flow). This applies the new compose (no `--token`, credentials
   mount) and recreates cloudflared in locally-managed mode.

6. **Confirm the tunnel came up locally managed**: container logs should show
   the configuration loaded from `/etc/cloudflared/config.yml` (and no
   remotely-managed/config-push activity). Remote dashboard ingress edits
   stop applying from this point.

## Verification checklist (per hostname)

For every route below: `curl` it and expect the app's normal response
(HTTP 200, or 30x to a login). **502/530 or a wrong app** means the route
does not match reality — fix `config.yml` in git (PR) and resync/redeploy.

```sh
for h in photos pocketid arcane vw backup budget timeline brique \
         brique-staging places places-staging santa santa-staging; do
  printf '%-30s %s\n' "$h.patates.club" \
    "$(curl -s -o /dev/null -w '%{http_code}' "https://$h.patates.club")"
done
```

| # | hostname | Caddy port | app behind it | note |
|---|----------|-----------|---------------|------|
| 1 | photos.patates.club | 8080 | immich-server:2283 | existing |
| 2 | pocketid.patates.club | 8081 | pocket-id:1411 | existing |
| 3 | arcane.patates.club | 8082 | arcane:3552 | existing |
| 4 | vw.patates.club | 8084 | vaultwarden:80 | existing |
| 5 | backup.patates.club | 8085 | actual_server:5006 | existing — pending finalization against the live dashboard list (suspect: 8085 is ActualBudget) |
| 6 | budget.patates.club | 8086 | zerobyte:4096 | existing — pending finalization |
| 7 | timeline.patates.club | 8087 | dawarich_app:3000 | existing |
| 8 | brique.patates.club | 8090 | brick-tracker:5000 | new route (prod); CNAME already exists |
| 9 | brique-staging.patates.club | 8089 | brick-tracker-preprod:5173 | new route |
| 10 | places.patates.club | 8093 | places:5173 | new route |
| 11 | places-staging.patates.club | 8092 | places-staging:5173 | new route |
| 12 | santa.patates.club | 8095 | santa:3000 | new route |
| 13 | santa-staging.patates.club | 8094 | santa-staging:3000 | new route |
| — | (any other hostname) | — | — | `http_status:404` catch-all must stay LAST |

The existing entries are untouched in this PR until the owner's live
dashboard ingress list arrives — `config.yml` becomes runtime truth at the
switch, so it must match reality exactly by then (see the header comment in
the file).

## Rollback

Re-add `--token ${CLOUDFLARE_TUNNEL_TOKEN}` to the cloudflared command in
`docker-compose.yml` (i.e. revert this change), then gitops sync + redeploy.
That returns the tunnel to remotely-managed and the untouched dashboard
config takes over again. Keep the old dashboard config untouched until local
mode is verified — it is the rollback. The credentials JSON can stay in the
state dir either way.

## Going forward

- New or changed routes: PR to `ReverseProxy/cloudflared/config.yml` (the
  `http_status:404` catch-all stays last; every service targets a Caddy site
  port from `ReverseProxy/Caddyfile`; CI validates this) → merge → Arcane
  gitops sync + redeploy.
- The Cloudflare UI stops being the source of truth after the switch: do not
  edit Public Hostnames there (except one-time DNS CNAMEs for new hostnames).
- Lost credentials JSON: regenerate from `CLOUDFLARE_TUNNEL_TOKEN` with step 2.
