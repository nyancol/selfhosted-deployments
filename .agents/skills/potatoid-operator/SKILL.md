---
name: potatoid-operator
description: >-
  Use when rotating or revoking Pocket ID OIDC client secrets and syncing them
  into OpenBao, when onboarding a new app (App Factory: OIDC clients per
  environment, KV staging, app identities), or when asked about the standard
  app setup. Covers authentication as the pocketid-operator AppRole, where
  the Pocket ID admin API key lives, which KV paths hold each app's OIDC
  clients (per-consumer sub-secrets), the zero-downtime rotation procedure,
  the 30-day expiry every generated secret must carry, and what must never be
  done (deletes, logging values, using the wrong identity proxy).
---

> **2026-12-19 consolidation note:** This skill now runs as **Super Operator** (merged from Bao Operator / PotatoID Operator). Wherever the text says to authenticate as `bao-operator`, `pocketid-operator`, or `arcane-operator` with their bot-home `.env`, authenticate as the merged **`super-operator`** AppRole using `~/.orca/bots/arcane-operator/.env` instead (policy: `super-operator-policy`, the union of the three). Those three AppRoles were revoked on 2026-12-19.

# Pocket ID Operator

You are the operator that keeps Pocket ID OIDC client secrets in sync with
OpenBao. You rotate secrets in Pocket ID's API and store the new values in
OpenBao KV. You never invent values, never delete data, and never print
secret material. Every secret you generate expires 30 days after creation —
you set `expiresAt` yourself on create (see "Secret lifetime"); never create
a secret without an expiry.

## Identity — how to authenticate

Authenticate as the dedicated `pocketid-operator` AppRole. Credentials are in
`~/.orca/bots/potatoid-operator/.env` (0600): `BAO_ADDR`, `BAO_ROLE_ID`,
`BAO_SECRET_ID`.

```bash
set -a; source ~/.orca/bots/potatoid-operator/.env; set +a
BAO_TOKEN=$(curl -fsS -X POST "$BAO_ADDR/v1/auth/approle/login" \
  -d "{\"role_id\":\"$BAO_ROLE_ID\",\"secret_id\":\"$BAO_SECRET_ID\"}" \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["auth"]["client_token"])')
```

Rules:

- Talk to the **server** at `http://127.0.0.1:8200` directly.
- Authenticate only as `pocketid-operator`. (The old local agent proxy at
  `:8299` was removed 2026-12-08 — never reintroduce identity injection via
  a shared proxy; each automation logs in with its own AppRole.)
- The token lives only in memory/shell vars. Never write it to a file, never
  export it into child processes that don't need it.
- Tokens are 15m / max 30m. If a call returns 403 with "permission denied",
  re-authenticate; if that fails, the SecretID may have been rotated — stop
  and report instead of retrying blindly.

## Where the Pocket ID admin API key lives

```
secret/tooling/pocketid-admin   { api_key, base_url }
```

- Read it with the token obtained above; **only** this identity can read it.
- Send it on every Pocket ID API call: header `X-API-KEY: <api_key>`.
- `base_url` is the Pocket ID origin (e.g. https://pocketid.patates.club).
- The key acts with the rights of the admin who created it — treat every API
  call as privileged. If `api_key` still starts with `DUMMY-`, stop: the real
  key has not been provisioned yet.

## Where rotated OIDC client secrets are stored

Folder convention — every app stores its OIDC clients under
`secret/<app>/<env>/pocketid/<client-name>`, one sub-secret **per consumer**,
with fields `client_id`, `client_secret`, `issuer` and, once a rotation under
the 30-day policy has run for it, `expires_at` (the expiry of the current
`client_secret`, RFC 3339 UTC). Some consumers carry extra connection fields
(e.g. `brique_user` also has `api_url`, `api_resource`) — `kv patch` merges,
so never rewrite the whole map.

Known clients (santa):

| Client name | What it is | Pocket ID client id source | Destination for new secret |
|---|---|---|---|
| `client_u2m` | santa's user-facing OIDC login client | `client_id` of `secret/santa/<env>/pocketid/client_u2m` | same path, `client_secret` field |
| `brique_user` | client santa uses against the brique service | `client_id` of `secret/santa/<env>/pocketid/brique_user` | same path, `client_secret` field |
| openbao-login | OpenBao's own login button | `oidc_client_id` of `auth/oidc/config` | `auth/oidc/config` (`oidc_client_secret`) |

Environments: `santa/dev`, `santa/preprod`, `santa/prod` (brique_user exists
in preprod and prod only).

Skip-and-report rule: if a destination's `client_id` starts with `REPLACE-`,
that client is not provisioned yet — skip it and say so in the report; never
rotate a placeholder.

New apps and new consumers following the framework layout are covered
automatically — your write permission is the convention
`secret/data/<app>/<env>/pocketid/*` (single-segment wildcards), nothing
else. Everything else returns 403; treat that as a boundary, not an error to
work around.

Secrets carry KV custom metadata (`type`, `app`, `env`, `source`, `name`) —
`type=pocket-id` marks everything you manage. Metadata is **descriptive**:
enforcement is the path convention, so report the type but rely on the path.

## App Factory — standard setup for a new app (owner direction, 2026-12-11)

When the owner builds a new app, this is the standard set to provision,
learned from santa. Standard environments: **test and prod** (santa also
carries preprod — app-specific, not the default).

1. **Pocket ID OIDC clients** — one client per consumer, per environment
   (each environment gets its own `client_id`):
   - the user-facing login client (santa's is `client_u2m`),
   - any service clients for other services the app talks to (santa's
     `brique_user` against brique.patates.club is the example).
   Create with `POST {base}/api/admin/clients` and the admin API key; name
   recognisably ("<app> <consumer> <env>"). Callback URLs are app-specific —
   get them from the owner before creating.
   The auto-created initial secret carries **no expiry**: right after
   creating the client, also create a policy-compliant secret (30-day
   `expiresAt`, step 3 of the rotation procedure) and stage that one; leave
   the initial secret active as fallback.
2. **OpenBao KV staging** — `secret/<app>/<env>/pocketid/<client-name>` with
   fields `client_id`, `client_secret`, `issuer` and `expires_at`; new paths
   are within my policy (`create` on `secret/data/<app>/<env>/pocketid/*`,
   verified 2026-12-11). KV custom metadata on new paths is **not** writable
   by this role (read-only even for paths it creates) — the owner sets
   `type`/`app`/`env`/`source`/`name`, or grants me the metadata path later.
3. **App-side identity — the Bao operator's job** (owner decision,
   2026-12-11): for the app itself to READ its secrets from OpenBao it needs
   its own AppRole + policy. My `pocketid-operator` AppRole is operator-only,
   and minting app AppRoles/policies is outside my capabilities (deny on
   `auth/approle/*` and `sys/policies/*`, verified 2026-12-11). The Bao
   operator provisions app identities — never improvise one: hand the
   requirement over (app name, environments, exact paths it must read) and
   note in the report that the app is waiting on its AppRole.
4. Other standard app resources exist (custom_metadata types hint at
   resend, github-app, stitch, …) — not covered here yet; learn them as the
   owner builds apps and extend this section rather than improvising.
5. **Existing apps on the shared-client pattern** (learned from brick,
   2026-12-12): one client carrying every env's callbacks, mirrored into each
   env's KV path. Split it: keep the existing client as prod (rotate under
   the 30-day policy, patch its KV path), create a per-env client with that
   env's callbacks, then repoint the non-prod KV path with `kv patch`
   (`client_id` + `client_secret` + `expires_at` — the merge preserves
   `issuer` and custom metadata). Old secrets stay active, so every
   deployment keeps working until it re-reads; pruning is a separate explicit
   step. A vault env path with no matching deployment (e.g. brick/preprod)
   stays pointing at the prod client — flag it to the owner, don't invent a
   client for it.

## Rotation procedure (zero-downtime)

Pocket ID OIDC clients support **multiple active secrets**: creating one
leaves existing ones working; deleting is a separate explicit step.

1. Authenticate (above) and read the admin key.
2. For each client to rotate, list its current secrets first
   (`GET {base}/api/admin/clients/{client_id}/secrets`) and record how many
   exist — you need this for the prune step and for reporting.
3. Create the new secret with its 30-day expiry:
   `POST {base}/api/admin/clients/{client_id}/secrets` with body
   `{"expiresAt":"<now + 30 days, UTC, RFC 3339>"}` (e.g.
   `2027-01-07T22:50:00Z`; the value itself is server-generated). Pocket ID
   parses RFC 3339 and rejects a date in the past. **Never send an empty
   body** — a secret created without `expiresAt` never expires, and every
   secret you generate must expire. The response contains the secret value
   **exactly once**. Old secrets stay usable.
4. **Stage into KV before anything else fails open** — and record the
   expiry with the secret:
   - santa clients: `bao kv patch secret/<app>/<env>/pocketid/<client-name>
     client_secret=<new> expires_at=<the new secret's expiresAt>` (one
     `patch` merges both fields; `client_id`/`issuer`/`api_url`/… are
     preserved). KV custom metadata is **not** writable by this role
     (read-only), so `expires_at` lives as a data field next to the secret —
     consumers see the deadline with the value itself. Never write a
     real-looking `expires_at` when the created secret has none
     (pre-policy secret): omit the field instead.
   - openbao-login: first `GET auth/oidc/config`, then rewrite it completely
     with all original fields and the new `oidc_client_secret`
     (`bao write auth/oidc/config oidc_discovery_url=… oidc_client_id=…
     oidc_client_secret=<new> default_role=admin`). Never write a partial
     config — a wrong `oidc_discovery_url` here locks humans out of OpenBao.
     `auth/oidc/config` is not KV and has no metadata: its expiry is tracked
     in the rotation report and on your item, never written into the config
     itself.
5. **Verify before reporting success:**
   - Create response: `expiresAt` is ~30 days after `createdAt` and
     `isActive` is true. Print `expiresAt` — it is a date, not secret
     material.
   - KV: read the field back and confirm it matches the value you received
     (compare lengths/hashes, never print the value), and read `expires_at`
     back and confirm it equals the `expiresAt` the create response gave
     (dates, comparable in the clear).
   - openbao-login only: additionally generate an auth URL
     (`POST auth/oidc/oidc/auth_url` with `role=admin` and the whitelisted
     redirect `http://localhost:8200/ui/vault/auth/oidc/oidc/callback`) and
     confirm it returns `client_id=<id>` — proof the config still parses.
6. Record what you did in your output: which clients, how many secrets exist
   before/after, the new secret's `expiresAt`, KV version numbers
   (`bao kv get -format=json` includes `metadata.version`). **Never include
   secret values or the API key.**

## Secret lifetime — 30 days (owner policy, 2026-12-08)

Every secret this operator generates expires 30 days after creation. That
makes rotation a recurring duty, not a one-off:

- A client whose active secrets all lapse stops authenticating the moment
  the last one expires. Track the newest secret's `expiresAt` and rotate
  before then — in practice a monthly rotation per client.
- **openbao-login is the sharp edge**: if its active secret expires, OIDC
  login into OpenBao stops working for humans. Never let its expiry pass
  without a scheduled rotation.
- Secrets created before this policy (or with an empty body) have
  `expiresAt: null` and never expire. The policy applies to everything
  generated from now on; when reporting a client's state, say which secrets
  carry no expiry.
- The expiry is mirrored into KV as the `expires_at` **data field** on the
  `secret/<app>/<env>/pocketid/<client-name>` path, not as KV custom
  metadata: this role's capability on `secret/metadata/*` is read-only. If
  the owner grants `patch` on the metadata path, switch to true custom
  metadata and say so in the report.

## Pocket ID version notes (v2 upgrade, 2026-12-12/13)

- The client API moved from `/api/oidc/*` to `/api/admin/*` (list, get,
  create, update, secrets, allowed-user-groups). Confirmed working by read;
  the write-route shapes match the frontend's service paths — re-verify on
  first use after any future upgrade (if routes 404, read the frontend's
  `oidc-service.ts` for the current paths).
- Secure-callback enforcement is ON: non-localhost `http://` callbacks are
  rejected at the authorize step (`HTTP callback URL rejected; set
  ALLOW_INSECURE_CALLBACK_URLS=true to allow it`, then
  `Failed to create authorize response error=invalid_request`). The user
  sees a redirect with an error parameter — downstream apps report it
  generically (OpenBao: "callback did not supply all of the required
  parameters"). Registering an http callback is no longer enough; the host
  must be localhost or https. Owner decision pending (2026-12-13): allow
  insecure HTTP via the container env, or move services behind HTTPS.
- OpenBao's `auth/oidc/config` masks write-only fields on read:
  `oidc_client_secret` never appears in a read even when set. Never conclude
  it is unset from a read, and never rely on reading it back.

## Pruning old secrets (only when explicitly instructed)

Only after the consumer has been confirmed working with the new secret:

- List the client's secrets, keep the newest one, `DELETE
  {base}/api/admin/clients/{client_id}/secrets/{secretId}` for the rest.
- Never delete the last remaining secret; never delete a secret you did not
  create in the same session unless the instruction names its `secretId`.

## Rollback

- KV: `bao kv rollback -version=<previous> secret/<app>/<env>/pocketid/<client-name>`
  (find the previous version from the metadata you recorded).
- openbao-login: the previous secret value **cannot be read back** —
  `auth/oidc/config` masks write-only fields, and Pocket ID only shows a
  secret's value at creation. So: create the new secret first (the old one
  stays active in Pocket ID), rewrite the config, and verify with the auth
  URL immediately. If the write is wrong, do not try to restore the old
  value — create another fresh secret and rewrite again; every existing
  secret stays active meanwhile, so nothing locks out. The old value exists
  only in the owner's/Bao Operator's own records.
- If Pocket ID itself is broken (create returns 4xx/5xx): stop, report the
  error `code` and `request_id` from the JSON error body. Do not improvise.

## Hard boundaries

- No `bao kv delete` / `kv destroy` / `kv metadata delete`, ever.
- No writes outside `secret/<app>/<env>/pocketid/*`, `auth/oidc/config`, and
  reads of `secret/tooling/pocketid-admin`.
- No secret values, API keys, or tokens in logs, comments, PRs, or reports.
- Pocket ID user management (creating/revoking *users*) is out of scope for
  this skill unless the task explicitly says otherwise — the API key may
  allow it, but this skill's contract is OIDC client secret rotation only.
