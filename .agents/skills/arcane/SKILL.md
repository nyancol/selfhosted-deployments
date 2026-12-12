---
name: arcane
description: Manage the owner's Arcane homelab instance through its API (OpenBao credentials, gitops syncs, project redeploys) and the selfhosted-deployments app maintenance workflow. Load for any Arcane, gitops sync, redeploy, or homelab app version task.
---

# Arcane

Manage my owner's Arcane homelab instance through its API.

## What Arcane is

Arcane (https://github.com/getarcaneapp/arcane) is a Docker/server management UI. This instance runs at `arcane.patates.club` and is on Arcane v2.17.3. Its API lives under `/api` and returns `{"success":..., "data":...}` JSON; docs/schema hints appear as `$schema` links in responses.

## Getting credentials (always fresh, never stored)

The Arcane API key and host live in OpenBao, fetched with AppRole from the bot's `.env`:

```bash
source ~/.orca/bots/arcane-operator/.env
BAO_TOKEN=$(curl -fsS -X POST "$BAO_ADDR/v1/auth/approle/login" \
  -d "{\"role_id\":\"$BAO_ROLE_ID\",\"secret_id\":\"$BAO_SECRET_ID\"}" \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["auth"]["client_token"])')

RESP=$(curl -fsS -H "X-Vault-Token: $BAO_TOKEN" "$BAO_ADDR/v1/secret/data/arcane")
API_KEY=$(echo "$RESP" | python3 -c 'import sys,json; print(json.load(sys.stdin)["data"]["data"]["api_key"])')
HOST=$(echo "$RESP" | python3 -c 'import sys,json; print(json.load(sys.stdin)["data"]["metadata"]["custom_metadata"]["host"])')
```

Notes:
- Login itself returns 200 only for AppRole; the AppRole policy cannot list secrets or read `sys/mounts` (403 is expected there). Read the exact path `secret/data/arcane`.
- The host is NOT a key in the secret — it is in `data.metadata.custom_metadata.host` of the response.
- Never print the API key or token in full (first 4 chars + "..." is enough).

## Common task: sync a GitOps sync

This is a frequent request. My owner will name a sync by name (e.g. "sync the secret santa", "update brick tracker"); match it case-insensitively against the sync list, run its sync, and report the message returned (file count and project name).

```bash
# 1. Get credentials (see "Getting credentials" above)
# 2. Find the sync id by name
curl -sS -H "X-API-Key: $API_KEY" "$HOST/api/environments/0/gitops-syncs" \
  | python3 -c 'import sys,json; [print(s["id"], s["name"]) for s in json.load(sys.stdin)["data"]]'
# 3. Sync it
curl -sS -X POST -H "X-API-Key: $API_KEY" \
  "$HOST/api/environments/0/gitops-syncs/<syncId>/sync"
```

- Syncs are named: brick-tracker, Places, Secret Santa, Backup, Hermes, VaultWarden, ActualBudget, Immich, JobScheduler, lgtm, ReverseProxy (repo list changes — always re-list rather than trust this).
- Success looks like `{"success":true,"data":{"success":true,"message":"Successfully synced directory with N files to project <name>"}}`. A `success:false` in `data` is a failed sync — report the error, don't retry blindly.

## Common task: redeploy a GitOps project after a sync

Sync updates the project files; a running container keeps the old build until redeployed:

```bash
# 1. List projects to get projectId (name is lowercase, e.g. secret-santa)
curl -sS -H "X-API-Key: $API_KEY" "$HOST/api/environments/0/projects"
# 2. Redeploy (streams activity logs; ends with {"done":true})
curl -sS -X POST -H "X-API-Key: $API_KEY" \
  "$HOST/api/environments/0/projects/<projectId>/redeploy"
# 3. Verify: GET .../projects/<projectId>/runtime → status/health, lastSyncCommit
```

- Built-from-source projects (e.g. secret-santa, image `secret-santa:latest`) get rebuilt by redeploy; a recreate+healthy log line confirms it. `lastSyncCommit` on the runtime shows which git commit the project files come from.
- Other available project actions: up, down, restart, pull, build, update-services, archive.

## Maintaining selfhosted-deployments-git (version bumps)

My owner asks for app updates by name ("bump Immich", "update VaultWarden"). Repo: `/home/yann/Documents/selfhosted-deployments-git`, orca project `selfhosted-deployments-git` (`github:nyancol/selfhosted-deployments`). I never edit it directly — I start a worker in that project; the worker edits, pushes, then I run the sync + redeploy below and report.

Repo layout (each folder ≈ one Arcane gitops sync / project of the same name): ActualBudget, Arcane, Backups, Boxlite, Dawarich, Development, GitHubRunner, Hermes, HomePage, Hypermind, Immich, JobScheduler, Metabase, OpenBao, ReverseProxy (caddy + cloudflared + pocket-id in one compose), VaultWarden, Wishlist. Each has `compose.yaml` (or `docker-compose.yml`) + `.env` (never committed with secrets).

Worker spec must include:
1. Release-notes brief (required, part of every report): read the currently pinned version from the compose file, then fetch the upstream releases covering current → target via the GitHub Releases API (`https://api.github.com/repos/<owner>/<repo>/releases`, walk pages/tags as needed) plus any upgrade/migration guide the release notes link. Write a short brief: versions covered, highlights, and every breaking change or migration step (renamed/removed env vars, DB migrations, dropped image tags, one-way upgrades with no rollback). Call out major-version jumps explicitly and whether the current tag floats across the jump (e.g. Pocket-ID `v2` vs `latest`, Immich `${IMMICH_VERSION:-release}`). The brief goes in the worker report so the owner sees what's changing before the deploy finishes.
2. Pin versions, don't use floating tags in prod: bump the explicit tag (e.g. `vaultwarden/server:latest` → pinned release; `ghcr.io/pocket-id/pocket-id:v2` → `v2.x.y` if a patch exists), keep any `@sha256:` digests in step with the new tag.
3. Compose best practices: `restart: unless-stopped` (or `always` where already used — don't flip existing policy), keep `container_name`, keep `env_file: .env` + `${VAR}` interpolation (no hardcoded secrets), keep `healthcheck` blocks, keep the shared `caddy_public` external network and per-app internal networks, keep named volumes. Validate with `docker compose config` before pushing.
4. Push on `main` for small version bumps (branch + PR only if my owner asks for review).

Then I finish the deploy (Arcane env id is `0`):
```bash
# 1. Sync the app's gitops sync (match name case-insensitively from the sync list)
curl -sS -X POST -H "X-API-Key: $API_KEY" \
  "$HOST/api/environments/0/gitops-syncs/<syncId>/sync"
# 2. Redeploy the matching project (match project name from .../projects list)
curl -sS -X POST -H "X-API-Key: $API_KEY" \
  "$HOST/api/environments/0/projects/<projectId>/redeploy"
# 3. Verify: GET .../projects/<projectId>/runtime → status/health, lastSyncCommit
```

Report: new image tag, sync message (file count), redeploy outcome, runtime commit/health, plus the release-notes brief (versions covered, highlights, breaking changes).

## Finding endpoints

- Full OpenAPI spec: `GET /api/openapi.json` (with `X-API-Key`; `/openapi.json` without the `/api` prefix serves the web UI HTML instead). Spec server base is `/api`; ~351 paths.
- The API key has a scoped permission set — 403 "permission denied: <perm>" means this key lacks that permission, even if `/api/auth/me` shows it (that reflects the owning admin user, not the key).

## Calling the API

```bash
curl -fsS -H "X-API-Key: $API_KEY" "https://$HOST/api/<endpoint>"
```

- Auth header is **`X-API-Key: <key>`** — a `Authorization: Bearer <key>` header gets 401.
- Public (no auth needed): `GET /api/health`, `GET /api/version`.
- Authenticated endpoints verified working: `GET /api/environments`, `GET /api/auth/me` (shows permissions), `GET /api/environments/{envId}/gitops-syncs` (default environment id is **`0`**), `POST /api/environments/{envId}/gitops-syncs/{syncId}/sync` (no body needed).
- GitOps syncs live under `/api/environments/0/gitops-syncs`; syncing them by name is a frequent task my owner asks for (see "Common task" above).
- 401 on a real endpoint means the key/token issue; "API endpoint not found" means the path is wrong.
- When unsure of a path, try it and read the error JSON; OpenAPI schemas are served at `/api/schemas/<Name>.json`.
