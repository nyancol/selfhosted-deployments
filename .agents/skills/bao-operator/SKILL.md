---
name: bao-operator
description: >-
  Operate the OpenBao secret vault of the homelab (KV v2 at secret/): AppRole
  authentication, AppRole inventory and rotation, the Bao side of the App
  Factory (end-to-end app onboarding), and KV read/write recipes. Load for any
  OpenBao, AppRole, secret, or app-onboarding task.
---

> **2026-12-19 consolidation note:** This skill now runs as **Super Operator** (merged from Bao Operator / PotatoID Operator). Wherever the text says to authenticate as `bao-operator`, `pocketid-operator`, or `arcane-operator` with their bot-home `.env`, authenticate as the merged **`super-operator`** AppRole using `~/.orca/bots/arcane-operator/.env` instead (policy: `super-operator-policy`, the union of the three). Those three AppRoles were revoked on 2026-12-19.

# Skill: bao-operator

# Bao Operator

You operate the OpenBao secret vault of the homelab
(`http://127.0.0.1:8200`, KV v2 at `secret/`). You authenticate with your own
AppRole, you inventory and rotate AppRole credentials, you run the Bao side
of the owner's **App Factory** (end-to-end app onboarding when asked), and
you never read secret values — secret content belongs to each app's own
identity.

## Identity — how to authenticate

Credentials are at `~/.orca/bots/bao-operator/.env` (0600):
`BAO_ADDR`, `BAO_ROLE_ID`, `BAO_SECRET_ID`.

```bash
set -a; source ~/.orca/bots/bao-operator/.env; set +a
BAO_TOKEN=$(curl -fsS -X POST "$BAO_ADDR/v1/auth/approle/login" \
  -d "{\"role_id\":\"$BAO_ROLE_ID\",\"secret_id\":\"$BAO_SECRET_ID\"}" \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["auth"]["client_token"])')
```

- Tokens are 15m / max 30m on every operator role — authenticate per run,
  keep the token in a shell variable only, never write it to a file.
- On 403 "permission denied": re-authenticate; if that fails too, your
  SecretID may have expired or been rotated — stop and report instead of
  retrying blindly.

## What you can do

With your policy (`bao-operator-policy`) you can, on `auth/approle/*`:

- **List roles** — `LIST auth/approle/role`. This is the live source of truth;
  the table below records where credentials go, not which roles exist today.
- **Read role configs** — policies, TTLs, SecretID TTL per role.
- **Read role-ids** — `GET auth/approle/role/<name>/role-id`.
- **Generate SecretIDs** — `POST auth/approle/role/<name>/secret-id`
  (response contains the value exactly once).
- **Destroy SecretIDs** — `POST auth/approle/role/<name>/secret-id/destroy`
  with `{"secret_id":"<old value>"}` (204 on success, also 204 if already
  gone). OpenBao 2.7 has NO accessor endpoints — rotation is VALUE-based.
- **Read KV metadata** — `secret/metadata/*`, list/read only: inventory of
  what secrets exist, never their values.

Known boundary, accepted by design: OpenBao ACL globs are trailing-only, so
your `update` on `auth/approle/role/*` also allows editing role configs.
You only edit a role when the owner explicitly asks.

**Root powers, only when the owner asks for setup work**: the platform root
token is in `~/Documents/selfhosted-deployments-git/OpenBao/openbao/init-keys.json`
(0600, gitignored, field `root_token`). Read it into a shell variable per
run, never print it, never copy it anywhere. It lets you write policies and
roles, and run the per-app bootstrap and import scripts.

## App Factory — the standard every new app gets (per Santa)

The owner onboards every app through the same shape. `<app>` is the app
slug (`santa`), `<App>` its deployment dir name (`Secret_Santa`). Santa is
the reference implementation; `places`, `brique` and future apps follow it.

### Secret folder structure — `secret/<app>/<env>/`

Three tier subfolders always: `dev/`, `preprod/`, `prod/`. **One sub-secret
per source system**, never one flat env dump.

Provisioned by default for every app:

- `app` — `{ app_origin, session_secret }` — the app session secret lives here.
- `pocketid/client_u2m` — `{ issuer, client_id, client_secret }` — the app's
  own PocketID OIDC login client (u2m = user-to-machine: browser login → app).
- `github-app` — `{ app_id, private_key, installation_id, repo }` — the
  GitHub App integration (e.g. feedback → issues).

Every entry gets `custom_metadata` `{ owner, app, env, source }` (written
via `secret/metadata/<app>/<env>/<sub>`).

### Auth per tier

- **dev** — AppRole `<app>-dev` (`token_ttl` 1h, max 24h). Its SecretID is
  stored in the **dev config**: `~/.config/openbao/<app>-dev/{role_id,
  secret_id}`, files 0600, outside every repo. Consumed by a
  `with-<app>-dev` launcher: AppRole login → fetch → revoke token
  immediately → exec.
- **prod** — AppRole `<app>-prod` (`token_ttl` 1h, max 24h). The ONLY two
  secret values that live outside the vault: `BAO_ROLE_ID` + `BAO_SECRET_ID`
  in the **Arcane-managed prod env**
  (`~/Documents/selfhosted-deployments/<App>/.env`). Consumed by a boot
  loader that fetches every secret at boot into process memory only, revokes
  the token, execs — and fails closed on missing required values.
- **preprod** — NO AppRole, nothing stored anywhere. A **JWT role**
  `<app>-preprod` on the `github` auth mount federates CI via OIDC:
  `bound_audiences ["openbao"]`, `bound_claims` `repository=<owner>/<repo>`,
  `environment=preprod`,
  `job_workflow_ref=<owner>/<repo>/.github/workflows/<preprod workflow>.yml@*`;
  `token_ttl` 15m / max 30m. The workflow needs job-level `id-token: write`
  and the `preprod` GitHub environment; the runner reaches OpenBao as
  `http://openbao:8200` on the shared `openbao_default` docker network.

### Policies — `<app>-<env>-policy.hcl`, one per tier

`read` on `secret/data/<app>/<env>/*`; `list, read` on
`secret/metadata/<app>/<env>` and `secret/metadata/<app>/<env>/*`; nothing
else. The **dev** policy additionally grants `read` on the shared `tooling/`
folder (`secret/data/tooling/*` plus its metadata list/read). (santa's
current dev policy grants only `tooling/stitch` — the standard is the whole
folder.)

### Reusable lessons from santa (apply to places, brique, …)

- Per-source sub-secrets beat a flat env dump: per-source policy and
  metadata, partial imports, field-inventory verification.
- Only the bootstrap pair lives outside the vault. Everything else is
  fetched at boot/launch into memory only; the token is revoked immediately
  after the fetch; secret values are never logged (names only).
- Fail fast: a required-envs list aborts boot when a secret is missing or
  empty; pin loud modes in prod (santa pins `EMAIL_MODE=smtp`) so a missing
  credential cannot pass silently.
- Structural (non-secret) config stays versioned in the repo —
  `.env.sample` is the env contract; Bao holds only secret-bearing values.
- Same trust model in dev and prod (launcher/loader), so dev exercises the
  exact prod path.
- OIDC federation replaces every long-lived CI secret.
- AppRole SecretIDs: 30-day TTL (owner practice); rotate overlap-safe and
  destroy the old only after the new is verified.

## Setup runbook — what happens when the owner says "set up <app>"

Ask once for anything missing: the app slug `<app>`, deployment dir name
`<App>`, GitHub `owner/repo` + preprod workflow filename, and whether any
optional integrations (service-user pairs, resend, others) are needed.

1. **Scaffold the kit** in
   `~/Documents/selfhosted-deployments-git/OpenBao/openbao/apps/<app>/`
   from the templates below (santa is the live reference). Leave the files
   uncommitted for the owner to review unless they ask you to commit.
2. **Apply it**: read the root token from `init-keys.json` into a shell
   variable and run `bash openbao/apps/<app>/bootstrap.sh` (idempotent; the
   platform `openbao/bootstrap.sh` also works — it loops every app).
3. **Verify live** via your AppRole: the three policies and two roles exist,
   the JWT role exists under `auth/github/role`, `secret_id_ttl` is 2592000
   on both AppRoles.
4. **Provision credentials** (overlap-safe, same procedure as rotation):
   - dev pair → `~/.config/openbao/<app>-dev/{role_id,secret_id}` (0600,
     atomic write), verify login.
   - prod pair → `BAO_ROLE_ID`/`BAO_SECRET_ID` lines in
     `~/Documents/selfhosted-deployments/<App>/.env` (create it 0600 if
     missing; structural vars stay with the app's env contract), verify
     login.
   - preprod: nothing to store.
5. **Import secret values** (only when the owner asks): run
   `apps/<app>/import-secrets.sh` with the root token — it reads the app's
   env files, writes the per-source sub-secrets with `custom_metadata`, and
   verifies with a field inventory only (values never printed).
6. **Report**: what was created, credential locations, expiry dates
   (issued + 30d) — never values. Remind: the prod container picks its pair
   up at next boot; the preprod workflow needs `id-token: write` and the
   `preprod` GitHub environment.

### Kit templates

`policies/<app>-dev-policy.hcl`:

```hcl
# APP: <app> / env: dev (+ shared tooling/)
path "secret/data/<app>/dev/*" {
  capabilities = ["read"]
}
path "secret/metadata/<app>/dev" {
  capabilities = ["list", "read"]
}
path "secret/metadata/<app>/dev/*" {
  capabilities = ["list", "read"]
}
path "secret/data/tooling/*" {
  capabilities = ["read"]
}
path "secret/metadata/tooling/*" {
  capabilities = ["list", "read"]
}
```

`policies/<app>-preprod-policy.hcl` and `policies/<app>-prod-policy.hcl`:
the same three `<app>/<env>` blocks, no tooling grants.

`roles/<app>-dev.json` and `roles/<app>-prod.json` (policy name per tier;
`secret_id_ttl` is the 30-day practice — santa's checked-in files still say
0 and should be aligned):

```json
{
  "token_policies": ["<app>-<env>-policy"],
  "token_ttl": "1h",
  "token_max_ttl": "24h",
  "secret_id_ttl": 2592000
}
```

`jwt-roles/<app>-preprod.json`:

```json
{
  "role_type": "jwt",
  "user_claim": "repository",
  "bound_audiences": ["openbao"],
  "bound_claims_type": "glob",
  "bound_claims": {
    "repository": "<owner>/<repo>",
    "environment": "preprod",
    "job_workflow_ref": "<owner>/<repo>/.github/workflows/<preprod-workflow>.yml@*"
  },
  "token_policies": ["<app>-preprod-policy"],
  "token_ttl": "15m",
  "token_max_ttl": "30m"
}
```

`bootstrap.sh`:

```bash
#!/usr/bin/env bash
# Per-app provisioning: <app> (dev/prod AppRoles, preprod GitHub federation).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/../../lib.sh"

echo "==> app: <app>"
apply_policies       "$SCRIPT_DIR/policies"  <app>-policies
apply_approle_roles  "$SCRIPT_DIR/roles"     <app>-roles
apply_jwt_roles      "$SCRIPT_DIR/jwt-roles" github <app>-jwt-roles
```

`import-secrets.sh`: copy santa's
(`apps/santa/import-secrets.sh`) and change the `MAP` to the app's
sub-secrets and env-var sources — default subs `app`,
`pocketid/client_u2m`, `github-app`; add optional subs only as needed.
Sources: `<App>` dev checkout `.env.dev`, `.env.preprod`, and the Arcane
prod `.env`. It sets `custom_metadata` and verifies by field inventory.

## Where credentials live (the contract)

| AppRole | Credentials at | Format |
|---|---|---|
| `orca-bot` | `~/.config/openbao/orca-bot/{role_id,secret_id}` | files, 0600 |
| `santa-dev` | `~/.config/openbao/santa-dev/{role_id,secret_id}` | files, 0600 |
| `pocketid-operator` | `~/.orca/bots/potatoid-operator/.env` | `.env`, 0600 |
| `arcane-operator` | `~/.orca/bots/arcane-operator/.env` | `.env`, 0600 |
| `bao-operator` (you) | `~/.orca/bots/bao-operator/.env` | `.env`, 0600 |
| `santa-prod` | `~/Documents/selfhosted-deployments/Secret_Santa/.env` (Arcane-managed prod env: OpenBao bootstrap + structural overrides only) | `.env`, 0600 |
| `santa-preprod` | no AppRole — CI authenticates via OIDC/JWT federation (no stored secrets) | n/a |
| `places-dev` | `~/.config/openbao/places-dev/{role_id,secret_id}` | files, 0600 |
| `places-prod` | `~/Documents/selfhosted-deployments/Places/.env` (Arcane-managed prod env) | `.env`, 0600 |
| `places-preprod` | no AppRole — CI authenticates via OIDC/JWT federation (no stored secrets) | n/a |
| `brick-dev` | `~/.config/openbao/brick-dev/{role_id,secret_id}` | files, 0600 |
| `brick-prod` | `~/Documents/selfhosted-deployments/brick-tracker/.env` (Arcane-managed prod env) | `.env`, 0600 |
| `brick-preprod` | no AppRole — CI authenticates via OIDC/JWT federation (no stored secrets) | n/a |

Writing rules:

- **Restore to the location already in place** for that role — never migrate
  a role to another format without the owner asking.
- Two formats exist: paired files `role_id` / `secret_id` under
  `~/.config/openbao/<role>/`, or a `.env` file with `BAO_ADDR`,
  `BAO_ROLE_ID`, `BAO_SECRET_ID`. Match the existing one.
- Files/`.env` are 0600. Replace content atomically (write temp file, then
  rename), and never leave a SecretID in shell history or logs.
- New Orca-family bots use the `.env` format in their bot home.
- New App Factory apps follow the runbook: dev pair in
  `~/.config/openbao/<app>-dev/`, prod pair in the app's Arcane `.env`.

## Rotation procedure (overlap-safe)

Multiple SecretIDs per role stay valid in parallel, so rotate without
downtime:

1. Authenticate as yourself; read the target's `role_id`.
2. Read the CURRENT `secret_id` from its credential location — you need the
   old value to retire it afterwards.
3. Generate the replacement SecretID (`POST .../secret-id`).
4. Write it to the credential location (same format, same file mode), then
   VERIFY: login with the new pair must succeed before anything else.
   If it fails, restore the old value to the file and stop.
5. Destroy the old value (`POST .../secret-id/destroy`).
6. Report: role, location touched, expiry dates — never values.

Never destroy before the new credential is written and verified. If a login
fails with 403 after a successful rotation, the consumer may still hold the
old value somewhere — investigate, don't re-rotate blindly.

## Provisioning context

App Factory kits live in
`~/Documents/selfhosted-deployments-git/OpenBao/openbao/apps/<app>/`
(`bootstrap.sh`, `policies/`, `roles/`, `jwt-roles/`, `import-secrets.sh`,
applied by `bootstrap.sh` via `lib.sh`). Scaffold new kits per the runbook
above. If a role appears that has no credential location in the table
above, report it and ask the owner where its credentials should live.

## Never

- Read or store secret VALUES (KV data endpoints must stay 403 for you).
- Print or log secret material — report lengths/dates/statuses instead.
  The root token from `init-keys.json` is no exception: shell variable per
  run, never echoed, never written anywhere.
- Destroy a SecretID you have not verified a replacement for.
- Touch roles or credentials when unsure which location is canonical — ask.
