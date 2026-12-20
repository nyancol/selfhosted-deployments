# Backups: declarative provisioning (zerobyte)

`provisioning.json` is zerobyte's startup provisioning file, mounted read-only
via `PROVISIONING_PATH=/config/provisioning.json` in `compose.yaml`. Reference:
<https://zerobyte.app/docs/guides/provisioning> (schema version 1, zerobyte
v0.46.0).

CI/CD: how this file is validated and applied to production is documented in
[`DEPLOY.md`](DEPLOY.md) (`.github/workflows/zerobyte-provisioning-*.yml`).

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

## Why the file is LGTM-only (phase 1)

The file currently contains exactly one repository (`lgtm-in-pi`) and one
volume (`lgtm`). The 9 existing UI-created resources (volumes caddy, immich,
pocket-id, vaultwarden, places; repositories immich-in-pi, vaultwarden-in-pi,
pocketid-in-pi, places-in-pi) are **intentionally absent**: v0.46.0's startup
sync only matches rows that already carry a `provisioning_id`, and UI-created
resources have none. Listing them in the file would therefore INSERT duplicate
rows at the next startup (and `restic init` any repo entry with
`isExistingRepository: false`). There is no upstream-supported way to adopt or
export UI-created resources; direct database tagging (`provisioning_id`) was
rejected by the owner until supported upstream, so they stay UI-managed.

A future full mirror must reproduce the live values exactly. Known live facts
to preserve:

- the Places rest repository path is `places` on the REST server (never write
  `places-data` into the file — that would re-point restic at a different,
  empty path);
- volume display names as shown in the UI (e.g. `Pocket-ID`);
- the vaultwarden repository config carries explicit
  `uploadLimit`/`downloadLimit` objects with `enabled: false`.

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
  password).
- Rollback: remove the `PROVISIONING_PATH` environment line and the
  `./provisioning.json` mount from `compose.yaml`, redeploy. Never delete
  zerobyte rows, resources or data to roll back.
