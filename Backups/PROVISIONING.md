# Backups: declarative provisioning (zerobyte)

`provisioning.json` is zerobyte's startup provisioning file, mounted read-only
via `PROVISIONING_PATH=/config/provisioning.json` in `compose.yaml`. Reference:
<https://zerobyte.app/docs/guides/provisioning> (schema version 1, zerobyte
v0.46.0).

## What the file can manage

- Schema v1 provisions **repositories and volumes only**. Backup jobs,
  schedules, retention policies and notification destinations are NOT
  file-supported — they stay API/UI-managed (create/edit them in the zerobyte
  UI or via a short-lived API key held in OpenBao).
- Every entry's `config` must carry a `backend` field equal to the entry's
  top-level `backend` (zod discriminated union — "No matching discriminator"
  otherwise). For the `directory` volume backend, `readOnly` must not be
  `true`; read-only enforcement comes from the compose `:ro` mount.
- Secret references `env://VAR` and `file://name` (under `/run/secrets/`) are
  supported for credential fields; none are needed today (the restic
  repository password is organization-level, the Pi REST server takes no
  credentials).

## Why the 9 UI-created resources stay UI-managed

The file currently contains exactly two repositories (`secret-santa-in-pi`,
`lgtm-in-pi`) and two volumes (`santa`, `lgtm`). The 9 existing UI-created
resources (volumes caddy, immich, pocket-id, vaultwarden, places;
repositories immich-in-pi, vaultwarden-in-pi, pocketid-in-pi, places-in-pi)
are **intentionally absent**: v0.46.0's startup sync only matches rows that
already carry a `provisioning_id`, and UI-created resources have none. Listing
them in the file would therefore INSERT duplicate rows at the next startup
(and `restic init` any repo entry with `isExistingRepository: false`). There is
no upstream-supported way to adopt or export UI-created resources; direct
database tagging (`provisioning_id`) was rejected by the owner until supported
upstream, so they stay UI-managed.

A future full mirror must reproduce the live values exactly. Known live facts
to preserve:

- the Places rest repository path is `places` on the REST server (never write
  `places-data` into the file — that would re-point restic at a different,
  empty path);
- volume display names as shown in the UI (e.g. `Pocket-ID`);
- the vaultwarden repository config carries explicit
  `uploadLimit`/`downloadLimit` objects with `enabled: false`.

## Secret Santa entries (PROPOSAL-ONLY, not yet applied)

The santa entries in `provisioning.json` are a **proposal**: current production
approval is LGTM-only, and merging this PR applies nothing. Applying them
requires a separate explicit owner step — manual Arcane gitops sync + zerobyte
project redeploy/recreate — followed by runtime/health checks and exact-delta
verification (zerobyte logs `Synchronized 2 provisioned repositories and 2
provisioned volumes`; then verify the new rows: repo `secret-santa-in-pi`
restic-init'd at `http://192.168.1.121:8000` path `secret-santa`, volume
`santa` mounted at `/santa-data`). There is no automatic apply on merge.

| Entry | id | details |
| --- | --- | --- |
| repository | `secret-santa-in-pi` | backend `rest`, url `http://192.168.1.121:8000`, path `secret-santa`, `isExistingRepository: false` (first apply runs `restic init` there, organization-level password) |
| volume | `santa` | backend `directory`, path `/santa-data`, backed by the read-only compose mount of external volume `secret-santa_secret-santa-data` (owned by the secret-santa stack; zerobyte never creates or writes it) |

Notes:

- The volume config intentionally omits `readOnly`: v0.46.0's directory
  schema accepts `readOnly` only as literal `false`, so `true` would fail
  validation. Read-only enforcement is the compose `:ro` mount alone.
- The mount is `/santa-data`, read-only. The playlist host directory is
  deliberately NOT mounted or backed up (owner explicitly accepted no
  playlist backup).
- The preprod stack's volume
  (`secret-santa-preprod_secret-santa-preprod-data`) is not backed up either.

### App-consistent snapshot — pending on the app PR

The app-consistent snapshot method is selected, but its configuration is
NOT in this PR and cannot be: the webhook endpoint origin/path, the measured
`WEBHOOK_TIMEOUT`, network reachability details and the scoped hook secret
are being designed in the secret-santa app PR. Webhooks are also per-backup-job
settings, and jobs are not file-provisionable in v0.46.0 (UI/API-managed).

When the app PR lands, apply these pieces (all in the Backups/zerobyte
deployment, none in provisioning.json):

1. `WEBHOOK_ALLOWED_ORIGINS=<scheme://host:port of the santa hook endpoint>`
   in zerobyte `environment:` (comma-separated if more than one).
2. If zerobyte reaches the hook via the host, `extra_hosts:
   - "host.docker.internal:host-gateway"`; if via a docker network, confirm
   santa's hook endpoint is reachable from zerobyte's network attachment
   (zerobyte is on `caddy_public`).
3. `WEBHOOK_TIMEOUT` set to the value measured against the app's snapshot
   endpoint (default is 60 s — do not leave a default for a snapshot that
   can exceed it).
4. Pre/post-backup webhook URLs + headers on the santa backup job (Advanced
   section), with a scoped `X-Zerobyte-Hook-Secret` header secret held
   in OpenBao — never a reusable account password or long-lived token, and
   never a secret value committed here.

Until then the santa backup (once applied) would run crash-consistent only.

## Behavior and rollback

- The file is applied **once at container startup**. Provisioned resources are
  updated in place on every restart using the stable `id` (the file then wins
  over UI edits for those resources); `delete: true` removes a provisioned
  resource on the next startup. Jobs/schedules keep referencing the numeric
  volume id / repository uuid, which provisioning never changes.
- Provisioning errors are logged (`Provisioning sync failed: …`) and
  non-fatal: zerobyte continues starting and simply skips the file.
- First-time creation of the lgtm repository with `isExistingRepository:
  false` runs `restic init` on the REST server at `http://192.168.1.121:8000`,
  path `lgtm-data`, using the organization-level restic password (no custom
  password). The santa repository follows the same rule on its first apply
  (path `secret-santa` on the same server).
- Rollback: remove the `PROVISIONING_PATH` environment line and the
  `./provisioning.json` mount from `compose.yaml`, redeploy. Never delete
  zerobyte rows, resources or data to roll back.
