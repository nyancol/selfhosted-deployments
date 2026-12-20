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

The file currently contains four repositories (`secret-santa-in-pi`,
`lgtm-in-pi`, `openbao-in-pi`, `brick-in-pi`) and four volumes (`santa`,
`lgtm`, `openbao`, `brick`). The 9 existing UI-created
resources (volumes caddy, immich, pocket-id, vaultwarden, places;
repositories immich-in-pi, vaultwarden-in-pi, pocketid-in-pi, places-in-pi)
are **intentionally absent**: v0.46.0's startup sync only matches rows that
already carry a `provisioning_id`, and UI-created resources have none. Listing
them in the file would therefore INSERT duplicate rows at the next startup
(and `restic init` any repo entry with `isExistingRepository: false`). There is
no upstream-supported way to adopt or export UI-created resources; direct
database tagging (`provisioning_id`) was rejected by the owner until supported
upstream, so they stay UI-managed. The `openbao` and `brick` entries are
applied (see their sections below — brick with the 2026-12-20T18:34:35 CET
owner-approved redeploy).

A future full mirror must reproduce the live values exactly. Known live facts
to preserve:

- the Places rest repository path is `places` on the REST server (never write
  `places-data` into the file — that would re-point restic at a different,
  empty path);
- volume display names as shown in the UI (e.g. `Pocket-ID`);
- the vaultwarden repository config carries explicit
  `uploadLimit`/`downloadLimit` objects with `enabled: false`.

## Secret Santa entries (merged desired state; APPLIED 2026-12-20 — job live, first snapshot + restore rehearsal passed)

The santa entries in `provisioning.json` are merged desired state on main
(PR #10, merge commit
`3246959f0fd6b447988ae209736902f074791946`, merged 2026-12-20T00:47:49Z)
and are now **applied**: the apply was **owner-approved and run by the
approved operator** on 2026-12-20 — the apply recreated the zerobyte
container as
`8b99dac966eb753ce8d03398b10ed1447e3d0eb7d79e8c6ceccd1d9284a60ffd` at
2026-12-20T10:55:10Z, and the running container carries the read-only
`/santa-data` mount and `WEBHOOK_ALLOWED_ORIGINS=http://santa:3000` /
`WEBHOOK_TIMEOUT=60` (the merged desired state is the running state). The
Pi REST server answers `santa/config=200` and `places/config=200`. The
backup job, a first manual snapshot and a scratch restore rehearsal
followed the same day — evidence in the snapshot section below. The
OpenBao platform backup itself was later **applied the same day** (2026-12-20
— see the "OpenBao coverage" section below for the full evidence). Still
explicitly open: the owner-deferred Santa 26-hour freshness probe (see the
monitoring note below). The temporary zerobyte API key was since **revoked
2026-12-20** (see the apply record below and the Places section).

### Live-policy status: merged state file-syncs automatically; apply requires a manual redeploy

How the merge was made safe (verified by coordinator reads before merging):
at 2026-12-20T00:40Z the **Backup** gitops sync (id
`22dede6a-b271-4f27-a422-fc5664c7f876`, project
`08b7886a-3afe-4db1-a4f2-e2aac01b11f9`) still had
`redeployPolicy=running` — with autoSync on, a merge could then have been
auto-redeployed (an automatic apply the owner had not approved; the PR was
blocked). At 2026-12-20T00:42Z the coordinator changed ONLY `redeployPolicy`
from `running` to `never` and verified the rest unchanged (`autoSync=true`,
`syncInterval=5`, `redeployAfterSync=false`, `pullImageAfterSync=false`,
branch `main`, `lastSyncCommit=462863c…`, zero core-setting mismatches,
project running; no sync or redeploy was triggered). PR #10 then merged as
`3246959f0fd6b447988ae209736902f074791946` at 2026-12-20T00:47:49Z.

Post-merge state, re-read read-only from Arcane before this doc edit
(2026-12-20T00:53Z, after the merge's automatic file sync fired):

- Sync: the 5-minute auto sync ran at 2026-12-20T00:52:34Z and moved
  `lastSyncCommit` to `3246959f0fd6b447988ae209736902f074791946`
  (`lastSyncStatus=success`) — the merged desired state (compose + file +
  doc) is now in the project files, automatically. Policy re-read unchanged:
  `redeployPolicy=never`, `autoSync=true`, `syncInterval=5`,
  `redeployAfterSync=false`, `pullImageAfterSync=false`, branch `main`.
- Runtime: project `backup` `status=running`; live container `zerobyte`
  (`a056d12ec0879666419fafde7595a73ddb8cb0b58de4ea86170cb6d845febf7f`,
  created 2026-12-19T18:51:26Z, "Up 6 hours") — the merge and the file sync
  caused no recreate. Direct container inspect: its env has
  `PROVISIONING_PATH` but neither `WEBHOOK_ALLOWED_ORIGINS` nor
  `WEBHOOK_TIMEOUT`, and its mounts have no `/santa-data` — the merged
  santa entries are NOT applied. (The project runtime's parsed
  `serviceConfig` does list the santa mount and webhook env now — that is
  the desired compose state from the synced files, not the running
  container.)

Therefore: **the merged desired state sat in the Backups project files
(auto sync completed at 2026-12-20T00:52:34Z) until the owner-approved
manual redeploy — run by the approved operator at
2026-12-20T10:55:10Z** (container
`8b99dac966eb753ce8d03398b10ed1447e3d0eb7d79e8c6ceccd1d9284a60ffd`), when
provisioning applied at container startup.
Automatic apply-on-merge remains impossible under this policy; if the
policy is ever changed back (or to any auto-redeploy mode), the
apply-is-gated warning returns and further merges of provisioning changes
must be re-gated the same way.

### The owner-approved apply step — performed 2026-12-20 by the approved operator

Apply is the explicit owner step — a manual Arcane gitops sync +
zerobyte project redeploy/recreate — followed by runtime/health checks and
exact-delta verification (zerobyte logs `Synchronized 2 provisioned
repositories and 2 provisioned volumes`; then verify the new rows: repo
`secret-santa-in-pi` restic-init'd at `http://192.168.1.121:8000` path
`secret-santa`, volume `santa` mounted at `/santa-data`). It was
**owner-approved and run by the approved operator**; the Arcane
provisioning apply itself used **no zerobyte API key**.

Performed 2026-12-20: the apply recreated the zerobyte container as
`8b99dac966eb753ce8d03398b10ed1447e3d0eb7d79e8c6ceccd1d9284a60ffd` at
10:55:10Z with the `/santa-data` read-only mount and
`WEBHOOK_ALLOWED_ORIGINS=http://santa:3000` / `WEBHOOK_TIMEOUT=60` in its
env; the Pi REST server answers `santa/config=200` and
`places/config=200`. The backup job, first manual snapshot and scratch
restore rehearsal followed the same day (evidence in the snapshot section
below).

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

### App-consistent snapshot — applied end-to-end: job live with warning/failure alerts, first snapshot + scratch restore rehearsal passed, public block holds; OpenBao coverage applied, Santa freshness probe still deferred

The santa operator has fixed the webhook integration contract; the endpoint
shipped in secret-santa app PR #66 (head
`48133aeb4d11c2e52d7253e97a786f638be5ec54`), which was **merged at
2026-12-20T10:44:21Z** as `56e0d82ec87a323de28d1c50ccffa9b0c3de057b`.
Arcane automatically redeployed the app at 10:44:59Z (before the owner
chose files-only), and the **owner-approved follow-up Santa redeploy has
since completed**, so the endpoint is live. Secret Santa project policy is
now `redeployPolicy=never`, `redeployAfterSync=false`,
`pullImageAfterSync=false`.

**The hook secrets are staged and the endpoint is enabled and verified.**
Separate prod and preprod values are staged as OpenBao KV **version 1**
(`secret/santa/prod/backup` and `secret/santa/preprod/backup`, field
`hook_secret`), expiring **2027-01-19T10:48:25Z**; the approved redeploy
delivered `SNAPSHOT_HOOK_TOKEN` to the app. Direct internal tests
(2026-12-20): no auth → `401`; wrong token → `403`; the staged token →
**`200` with `status ok` and `integrity ok`** — the snapshot ran in
**25 ms**, producing a **450560-byte** `/data/app-backup.db` with
`integrity_check` ok and **zero leftover temp files**. An authenticated
public request with the real bearer token still returns **404 with a
zero-byte body** — the Caddy block holds even for fully authenticated
callers.

**Rollout completed 2026-12-20, all owner-approved.** The explicit zerobyte
apply recreated the container as
`8b99dac966eb753ce8d03398b10ed1447e3d0eb7d79e8c6ceccd1d9284a60ffd` at
10:55:10Z with the `/santa-data` read-only mount and
`WEBHOOK_ALLOWED_ORIGINS=http://santa:3000` / `WEBHOOK_TIMEOUT=60` in env —
the merged provisioning state is now the running state. The Pi REST server
answers `santa/config=200` and `places/config=200`. Job `8WfAP7pV`
(`secret-santa-backup-to-pi`) is **enabled**: cron `40 03 * * *`
Europe/Paris (next run 2026-12-21T03:40:00+01:00), `keepLast 10`, include
only `/app-backup.db` + `/ads`, exclude the live
`app.db`/`app.db-wal`/`app.db-shm` and playlist content, `maxRetries 2` /
`retryDelay 15`, pre-webhook `POST http://santa:3000/api/v1/backup/snapshot`
with `Authorization: Bearer` auth. A manual run (task
`01a2931b-0f86-7162-bc6f-a1554e151cc1`) **succeeded**: snapshot `7cf9bdde`
contains only `app-backup.db` and four ads files — no live DB, WAL, SHM or
playlist content.

**Scratch restore rehearsal passed (2026-12-20):** the snapshot was
restored into a scratch container; `integrity_check` ok before boot; app
health returned HTTP 200 with db ok; spot counts showed 14 users and
1 event; the scratch container, volume and temp dirs were removed
afterwards; prod (container `e804417d`, DB size/mtime) was unchanged
throughout.

**Monitoring — decided and verified (2026-12-20):** the owner approved one
Discord test plus warning/failure assignment for the santa backup job, and
**deferred the separate Santa 26-hour freshness probe** (not designed, not
implemented — it remains an owner-decision item, not a task to build).
History: destination id `1` (`discord`) had been `status=error` from a
2026-12-18 Docker DNS failure and job `8WfAP7pV` had no notification
assignments; a read-only `nslookup` from the zerobyte container had since
resolved `discord.com`. Acting on the approval: the existing destination
id 1 test notification was sent at **2026-12-20T11:24:31Z** and returned
**HTTP 200**, with read-back showing `status=healthy` and
`lastError=null`; the assignment `PUT` returned **200** and a `GET`
verified **scheduleId 7 / destinationId 1** with `notifyOnStart=false`,
`notifyOnSuccess=false`, `notifyOnWarning=true`, `notifyOnFailure=true`.
Job outcome alerts are therefore current for **warning/failure**; start
and success stay silent by configuration.

**Still explicitly open:** the owner-deferred Santa 26-hour freshness
probe, and the OpenBao job's key revocation (the zerobyte admin key was
**revoked 2026-12-20** — see the apply record below; the OpenBao job's key
is likewise pending owner revocation). The
OpenBao platform backup itself is **applied** (see the "OpenBao coverage"
section above); its remaining gates are only the owner-scheduled quarterly
scratch rehearsal and the OpenBao job's key revocation. No token values are
recorded anywhere in this repo.

The owner chose to block the hook's public path at Caddy first, and that
block is now **merged and live**: ReverseProxy PR #12 in this repository
merged at 2026-12-20T10:20:52Z as
`100703564d03158919a1c4799800e6a562c3b34c` (approved head
`7b3a5e00b82ee028e4d85e08d0a0413e6010b53b`). It adds an exact-path matcher
on `/api/v1/backup/snapshot` to the santa-staging (`:8094`) and santa prod
(`:8095`) site blocks, responding `404` before the `reverse_proxy` handler
(`respond` sorts ahead of `reverse_proxy` in Caddy's default directive
order), so the route is not publicly disclosed.

Recreation and live-verification evidence (2026-12-20):

- The default ReverseProxy redeploy did **not** recreate Caddy (the
  Caddyfile is a bind mount; a plain redeploy recreates nothing when the
  compose config itself is unchanged). The owner then approved and ran a
  **forceRecreate** redeploy, which created the running Caddy container
  `dfdf45a2b4a8abec73a3cea140ce8f5a71b242ecf7d845676a26f2f921b540e9` at
  2026-12-20T10:42:44Z. An HTTP/2 stream error surfaced during the redeploy
  window; it did **not** prevent the recreation — Arcane returned to
  `running` with all three ReverseProxy services (caddy, cloudflared,
  pocket-id) up at 10:43Z.
- Public prod `:8095` and staging `:8094`: `/api/v1/backup/snapshot` and its
  query variant return **404 with zero-byte bodies** — blocked before any
  proxying.
- Public prod `:8095`: `/` and `/api/health` return `200`;
  `/api/v1/backup/snapshotX` still proxies to the app (observed `401`,
  24 bytes, in this check just before the 10:44:59Z santa redeploy) — only
  the exact hook path is blocked, other paths still proxy.
- Public staging `:8094`: `/`, `/api/health` and `/api/v1/backup/snapshotX`
  return `502` because `santa-staging` is absent — the standing preview-slot
  condition — while the exact hook path is still blocked before proxying.
- Direct from the running zerobyte (the approved origin, bypassing Caddy):
  `http://santa:3000/` returns `200`. The hook
  `http://santa:3000/api/v1/backup/snapshot` returned `401` while app PR
  #66 was unmerged and `404` while `SNAPSHOT_HOOK_TOKEN` was unset (fails
  closed); after the tokens were staged and the approved Santa redeploy
  delivered them, it answers as described above (`401` no auth / `403`
  wrong token / `200` staged token). Staging DNS (`santa-staging`) is
  absent — the same existing preview-slot condition, not a block failure.
- The Backups project was not touched by the ReverseProxy redeploy (at
  that time `redeployPolicy` was still `never` and the zerobyte had no
  santa mount and no `WEBHOOK_*` env); the explicit zerobyte apply followed
  at 10:55:10Z — see the rollout record above.

The approved webhook origin is unchanged and unaffected by the block: direct
zerobyte → santa container traffic to
`http://santa:3000` (`http://santa-staging:3000` for the preprod hook twin),
which bypasses Caddy entirely. What the merged provisioning state already
carries:

- zerobyte env (running since the 2026-12-20T10:55:10Z apply):
  `WEBHOOK_ALLOWED_ORIGINS=http://santa:3000`
  and `WEBHOOK_TIMEOUT=60` are in the running container. The origin is the
  santa container itself — both
  stacks are on `caddy_public` (re-verified 2026-12-20: direct
  `http://santa:3000/` from the running zerobyte returns `200`), so no
  shared-network or `extra_hosts` change is needed. The public Caddy
  fallback `https://santa.patates.club/...` is NOT proposed.
- 60 s is the upstream default and the operator's minimum (the snapshot is
  expected to take seconds). First internal measurement: the verified hook
  run completed in 25 ms; the first real job run (manual task
  `01a2931b-0f86-7162-bc6f-a1554e151cc1`) succeeded, so the hook also
  completed within the 60 s timeout. Re-check only if job durations grow.

Apply record (per-job via the **zerobyte API** — jobs and webhooks are not
file-provisionable in v0.46.0; created/triggered 2026-12-20 by the
approved operator after the 10:55:10Z zerobyte apply, **not through the
browser UI**):

1. Job `8WfAP7pV` (`secret-santa-backup-to-pi`), **enabled**: cron
   `40 03 * * *` Europe/Paris (next run 2026-12-21T03:40:00+01:00),
   `keepLast 10`, `maxRetries 2` / `retryDelay 15`. Created through the
   zerobyte API with an `X-API-Key` header.
2. Path selection exactly as designed: include only `/app-backup.db` and
   `/ads`; exclude the live `app.db`/`app.db-wal`/`app.db-shm` and
   playlist content.
3. Pre-backup webhook: `POST http://santa:3000/api/v1/backup/snapshot`
   with `Authorization: Bearer <SNAPSHOT_HOOK_TOKEN>`. No post-backup
   webhook — the operator specified none; do not invent one.
   Auth behavior verified 2026-12-20: no auth `401`, wrong token `403`,
   staged token `200` — a missing or mis-staged secret fails the backup
   loudly instead of snapshotting unauthenticated.
4. Secret staging — **done (2026-12-20)**: separate prod/preprod values
   staged as OpenBao KV version 1 at `secret/santa/prod/backup` /
   `secret/santa/preprod/backup`, field `hook_secret`, expiry
   2027-01-19T10:48:25Z; the approved Santa redeploy delivered
   `SNAPSHOT_HOOK_TOKEN` to the app. Zerobyte stores webhook header values
   as plaintext in its DB and webhooks are not file-provisioned, so the
   same value must be injected into the job header through the approved
   API secret-handling flow — never into git, compose,
   provisioning.json or logs. The value stays out of this repo.
5. Manual first run — **done (2026-12-20)**: task
   `01a2931b-0f86-7162-bc6f-a1554e151cc1` triggered through the same
   zerobyte API (`X-API-Key`) **succeeded** — snapshot `7cf9bdde`
   (first-run evidence above).

API key used for the job/task calls: the short-lived zerobyte admin key
held in OpenBao at `secret/tooling/zerobyte-admin`, read by the approved
operator under the temporary single-path super-operator grant and sent as
`X-API-Key`. **Revoked 2026-12-20:** the owner revoked this key in
zerobyte Settings (recorded 2026-12-20 during the Places rollout prep —
see the Places section; the earlier "not yet revoked" state stood until
then). Any remaining OpenBao KV/grant cleanup stays its own owner-gated
step, and no zerobyte API key is available for new API work until a fresh
short-lived key is staged. The
key value is never recorded anywhere in this repo; the Arcane provisioning
apply itself used no zerobyte API key.

Snapshot semantics (mechanism confirmed on the first real run): the
endpoint runs an
online better-sqlite3 `db.backup()` to a temp file in `/data`, fsync +
atomic rename to `/data/app-backup.db`, then `PRAGMA integrity_check`; any
failure or non-ok integrity returns non-2xx, which fails the pre-backup
hook and stops the backup before restic runs.

**Never back up the live SQLite files directly.** Backing up the live
SQLite file is NOT
application-consistent: a plain file copy of `app.db` can miss transactions
that are only in the WAL and can capture a torn state. The app-consistent
path is now verified end-to-end — endpoint verified, first snapshot
`7cf9bdde`, scratch restore rehearsal passed — so keep the job's
include/exclude rules exactly as configured: include only `/app-backup.db`
and `/ads`, never the live DB files.

**Job selection (as configured on job `8WfAP7pV`)** — paths relative
to the volume (zerobyte mounts it at `/santa-data`):

- include ONLY `/app-backup.db` (the webhook's atomic snapshot artifact;
  `/santa-data/app-backup.db` in the container) and `/ads`
  (`/santa-data/ads`);
- exclude the live `app.db`, `app.db-wal`, `app.db-shm`
  (`/santa-data/app.db*`) — they are never app-consistent and must never be
  snapshotted directly;
- exclude playlist content — the owner explicitly accepted no playlist
  backup.

## OpenBao coverage — APPLIED 2026-12-20: job live, first snapshot + manifest verified

The OpenBao platform backup (designed in
[OpenBao/BACKUP-DESIGN.md](../OpenBao/BACKUP-DESIGN.md) §6 recorded decisions +
restore procedures in [OpenBao/RESTORE-RUNBOOK.md](../OpenBao/RESTORE-RUNBOOK.md))
was **owner-approved and applied end-to-end on 2026-12-20** — the merged
desired state of PR #19 (merge commit
`f5fd3005bc91c96fb6811f966e3dcfc361bd6ed8`) is now the running state, applied
in the approved credential-first order with no auto-apply anywhere (both the
OpenBao and Backup gitops syncs advanced to that commit with
`redeployPolicy=never` on both; every apply below was an explicit owner
action). The Backups-side desired state that went live:

- `provisioning.json` entries (schema v1 shapes; nothing existing adopted,
  duplicated or modified) — now provisioned rows:
  - repository `openbao-in-pi` ("OpenBao in Pi") — backend `rest`, url
    `http://192.168.1.121:8000`, path `openbao`,
    `isExistingRepository: false`;
  - volume `openbao` ("OpenBao") — backend `directory`, path
    `/openbao-snapshots` (the runner's staging parent dir).
- `compose.yaml` mounts the host backups dir **read-only**
  (`/home/yann/Documents/selfhosted-deployments-state/OpenBao/backups:/openbao-snapshots:ro`)
  — zerobyte/restic only read; the openbao-snapshot runner alone writes, and
  only inside `auto/`. The preserved pre-cutover artifacts in that parent dir
  (`openbao-pre-arcane-20261219T121520Z.snap`, `compose-pre-arcane.yaml`) are
  never touched by the runner's prune (exact-name pairs inside `auto/` only)
  and are excluded from the job include filter.
- `WEBHOOK_ALLOWED_ORIGINS=http://santa:3000,http://openbao-snapshot:8080` —
  the santa origin preserved (comma-separated syntax per the zerobyte docs).
- The runner webhook is internal-only (`http://openbao-snapshot:8080` on
  `caddy_public`; no published ports, no Caddy route). Its bearer secret
  lives in the Arcane-managed deployment `.env` (0600, gitignored) and was
  delivered to the job header through the approved secret-handling flow —
  same plaintext-in-zerobyte-DB caveat as santa; never into git, compose,
  provisioning.json or logs.

### Job settings — as created and live (job `openbao-backup-to-pi`, created 2026-12-20)

The backup job was created through the zerobyte API with the OpenBao-held
short-lived admin key (the same approved secret-handling flow as santa job
`8WfAP7pV`; **the key's revocation remains pending owner action** — see the
santa apply record below). Job id 8, shortId `YiwhIVlh`, **enabled**:

- cron `10 03 * * *` Europe/Paris (first scheduled run:
  2026-12-21 03:10 Europe/Paris), zerobyte retention `keepLast 30`,
  `maxRetries 2` / `retryDelay 15`;
- include `/auto`, exclude `/auto/.tmp-*` (plus the runner-side exact-pair
  prune keeping the newest 3 pairs; the preserved pre-cutover artifacts in
  the parent dir are outside `auto/` and are never matched) — and **never**
  the live raft data dir (no live `/openbao/data` copy is mounted anywhere);
- pre-backup webhook `POST http://openbao-snapshot:8080/snapshot` with
  `Authorization: Bearer` (value from the deployment `.env`, never printed);
  a non-2xx fails the backup before restic runs;
- Discord destination id 1 assigned **warning/failure only**
  (start/success silent), read-back verified.

**Owner decision 2026-12-20 (standing): no independent runner freshness
probe.** The runner contains no restic, no Discord webhook and no marker.
Backup alerting is zerobyte's own per-schedule failure/warning notifications
through the existing healthy Discord destination id 1; the owner explicitly
accepted that a silently stopped or disabled zerobyte/schedule (or a broken
destination) alerts nobody. A restic integrity-check job for this repo stays
**deferred while JobScheduler is stopped** (approved deferral, not an open
choice).

### The owner-approved apply — performed 2026-12-20, step by step

Both standing prerequisites were in place before any apply step: the
**escrow** (owner decision 2026-12-20 — offline encrypted copies of
`init-keys.json` and the restic password on a **USB key kept off-host,
owner-maintained**; the owner periodically confirms the key exists, is
readable, and holds current copies — non-secret documented procedure only)
and the **separate owner apply approval**. Every step below was explicitly
owner-approved and executed in the credential-first order of
BACKUP-DESIGN.md §4:

1. **Merge → sync (files only):** both gitops syncs (OpenBao, Backup)
   advanced to `f5fd3005bc91c96fb6811f966e3dcfc361bd6ed8` with
   `redeployPolicy=never` on both — nothing auto-applied.
2. **Identity first (root, one-time, owner-run):** the runner `auto/`
   staging dir was created at
   `/home/yann/Documents/selfhosted-deployments-state/OpenBao/backups/auto`
   mode 0700, beside the preserved pre-cutover artifacts (untouched);
   `openbao/backup/bootstrap.sh` ran once with root (token never printed or
   stored), creating `openbao-backup-policy` and the `openbao-backup`
   AppRole; role TTLs verified live: token 15m / max 30m / SecretID 30d.
3. **Deployment `.env` (0600, gitignored):** 30-day SecretID + webhook
   secret staged into the Arcane-managed `.env`; AppRole login verified.
   No secret values in git or logs.
4. **Read-first capability test — PASSED:** the read-only policy suffices
   for the official raft snapshot save (HTTP 200, gzip magic, ~140 KB);
   `sudo` NOT granted; the test token was revoked and the test artifact
   removed.
5. **Manual OpenBao redeploy:** the `open_bao` container was NOT recreated
   (service config unchanged — no reseal, no unseal needed;
   `/v1/sys/health` 200 initialized/unsealed/not-standby). The
   `openbao-snapshot` runner started: healthy, image digest exactly
   `openbao-snapshot-runner@sha256:418db9cefcf4e499c461a299d8ea5a70f7b3776fa74f4b96f8b67b112061a771`,
   no restic in the image, `/health` 200, `auto/` 0700.
6. **Explicit zerobyte redeploy:** recreated the zerobyte container
   (`cbbb2475a048…`, created 2026-12-20T17:29:47+01:00); startup log
   `Synchronized 3 provisioned repositories and 3 provisioned volumes`. New
   resources live: repository "OpenBao in Pi" (id
   `01a29449-c8f1-720d-9e48-a50bb7e70050`, shortId `zE2-Y3Xl`, rest path
   `openbao`, status healthy, `provisioningId` set) and volume "OpenBao"
   (id 8, shortId `fuxrWCZB`, `/openbao-snapshots`, `provisioningId` set).
   All pre-existing repositories/volumes/jobs untouched; santa prod
   container `e804417d` and DB size unchanged; public santa health 200.
7. **Job + webhook + Discord routing:** created as recorded above.
8. **Backup-now test — SUCCEEDED** (task
   `01a2944b-07c5-77db-83e7-fcabe04f49b4`): the pre-webhook fired, the
   runner produced `openbao-20261220T163114Z.snap` (149,539 bytes, gzip) +
   `openbao-20261220T163114Z.manifest.json` (2,664 bytes) in `auto/`
   (mode 0600); the manifest sha256 matches the snap byte-for-byte;
   `source_git_commit` = `f5fd3005bc91c96fb6811f966e3dcfc361bd6ed8` (the
   synced era); the inventory is metadata-names-only (24 KV names, depth-2
   bounded/truncated as designed; 9 AppRole role names including
   `openbao-backup`; no values). Restic snapshot `70de09a0` captured exactly
   `/openbao-snapshots/auto` with the two files — nothing else, no parent
   artifacts. Next nightly run: 2026-12-21 03:10 Europe/Paris.

**Gates that remain:** the quarterly scratch restore rehearsal
(owner-scheduled, not yet run — RESTORE-RUNBOOK.md §6) and the revocation of
the temporary zerobyte admin API key (pending owner action, same as the
santa apply's pending revocation). Escrow is in place (USB key, above); no
further apply gates are open.

## Brick entries (merged desired state; APPLIED 2026-12-20 — the owner-approved 18:34:35 CET redeploy recreated zerobyte with the Brick mount, origin and provisioning entries live)

The brick entries in `provisioning.json` (plus the compose mount and the
webhook origin) are the decided desired state for Brick Master Tracker
backups — owner decision 2026-12-20 (item 59): nightly app-consistent
snapshots of the brick prod data — and they are now **applied**: the
owner-approved Backups manual redeploy at 2026-12-20T18:34:35 CET
recreated the zerobyte container with the Brick volume mounted read-only
at `/brick-data`, `WEBHOOK_ALLOWED_ORIGINS` including
`http://brick-tracker:5000`, repository `brick-in-pi` restic-initialized
on the Pi REST server (`brick/config` answered 200) and all four
provisioned repositories and all four provisioned volumes synchronized at
startup. The merge that landed these files (PR #21, `6a96ccf`) had only
file-synced them — the apply stayed owner-gated and happened as an
explicit, separate manual redeploy; the standing `redeployPolicy=never`
policy was never relaxed.

The 9 UI-managed resources stay untouched (no adoption, no duplicates, no
deletions); the pre-existing santa/lgtm/openbao entries are byte-for-byte
unchanged.

| Entry | id | details |
| --- | --- | --- |
| repository | `brick-in-pi` | backend `rest`, url `http://192.168.1.121:8000`, path `brick`, `isExistingRepository: false` — applied: the first apply ran `restic init` there (organization-level password — same rule as the santa and lgtm repositories; `brick/config` answered 200) |
| volume | `brick` | backend `directory`, path `/brick-data`, backed by the read-only compose mount of external volume `brick-tracker_brick-tracker-data` (owned by the brick-tracker stack; zerobyte never creates or writes it) |

Notes:

- The volume config intentionally omits `readOnly` (v0.46.0's directory
  schema rejects `readOnly: true`); read-only enforcement is the compose
  `:ro` mount alone — same as santa.
- **Ordering gate — resolved 2026-12-20:** the external volume
  `brick-tracker_brick-tracker-data` **exists and holds prod data** —
  the canonical bind→volume swap merged in Brick-Master-Tracker PR #22
  (`c89178b4`,
  https://github.com/nyancol/Brick-Master-Tracker/pull/22) and the brick
  Arcane project ran it live (owner-approved redeploys 18:26/18:33 CET).
  The Backups redeploy therefore landed the `/brick-data:ro` mount at
  18:34:35 CET without the external-volume-not-found startup failure that
  the ordering gate guarded against.
- The brick preprod volume (`brick-preprod_brick-tracker-preprod-data`) and
  the dev checkout data stay **not backed up** — disposable by design, never
  a restore source or target for prod.

### Data placement — prod moved to the external named volume (DONE 2026-12-20)

Prod brick data **no longer lives on a bind mount**: the owner decision
(item 59) moved it to the external named volume
`brick-tracker_brick-tracker-data` (santa pattern), still mounted at
`/app/data` covering `brick.db` (SQLite WAL), its WAL/SHM sidecars and
`uploads/`. The canonical swap is **Brick-Master-Tracker PR #22** —
"chore(compose): mount prod data on external named volume
`brick-tracker_brick-tracker-data`", merged 2026-12-20 as
`c89178b4` (https://github.com/nyancol/Brick-Master-Tracker/pull/22) — and
the brick Arcane project runs it live (owner-approved redeploys
2026-12-20 18:26/18:33 CET). The owner ruled brick follows the
santa/places pattern: **each app repo owns its compose**, so the swap lives
in Brick-Master-Tracker and the mirror copy this repo briefly recorded
(the former `brick-tracker/compose.yaml`) was removed once PR #22 merged.

### Brick migration executed — the durable record (2026-12-20, ~18:26–18:34 CET, explicit owner order via item 59)

The one-time bind→volume migration (cold-copy sequence: stop brick, copy
the complete bind-dir contents, integrity-check, switch compose, recreate,
verify, quarantine) **executed on explicit owner order via item 59**:

- external volume `brick-tracker_brick-tracker-data` created and populated
  from the bind dir with checksum-verified contents (only the derived
  `-shm` sidecar differed — the read-only verification open had touched
  it; it is rebuildable);
- `PRAGMA integrity_check` returned `ok` on the copied database; row
  counts identical on all 8 tables;
- the container was recreated on the volume and `GET /api/healthz`
  answered 200; the image was rebuilt at 18:33:56 CET with the endpoint
  code;
- the old bind dir was **quarantined in place** — the untouched instant
  rollback source; removing it is a later owner decision;
- the canonical compose switch is **Brick-Master-Tracker PR #22**, merged
  as `c89178b` (live; the app repo owns its compose).

**Evidence record of record:** the app-factory manifest
`apps/brick/app.json` → `operations.backup` in
[nyancol/app-factory](https://github.com/nyancol/app-factory) — this block
is the compact record, the manifest is the evidence record of record. The
Brick-Master-Tracker ops-data skill (`.agents/skills/ops-data/SKILL.md`)
remains the **restore** runbook of record; it carries no migration section
(Brick PR #22 merged with the compose commit only).

### Canonical compose home — resolved (owner ruling)

The merge-time owner question recorded when the brick entries landed here
(PR #21) is resolved: the live brick-tracker Arcane sync deploys
`compose.yaml` from **nyancol/Brick-Master-Tracker@main**, the owner ruled
each app repo owns its compose (santa/places pattern), and Brick
PR #22 (`c89178b4`) is the canonical volume swap — merged and live (brick
Arcane redeploys 2026-12-20 18:26/18:33 CET). The former
`brick-tracker/compose.yaml` mirror in this repo is removed, and the
short-lived `brick-tracker/MIGRATION.md` runbook copy went with it — its
execution record lives in the "Brick migration executed" block above and
in the app-factory manifest's `operations.backup`; the
auto-redeploy risk flagged then (redeployPolicy=always would have applied
the swap onto an empty volume) did not turn into an unapproved cutover —
the swap went live through owner-approved redeploys.

### Consistency method — decided: app-consistent snapshot (endpoint ships separately)

The owner decided the santa-proven method: zerobyte's fail-closed
**pre-backup webhook** triggers the app's snapshot endpoint, which writes an
online better-sqlite3 `db.backup()`/`VACUUM INTO` artifact with fsync +
atomic rename and gates success on `PRAGMA integrity_check`; any failure
returns non-2xx and stops the backup before restic runs. The brick endpoint
ships in the application repository (Brick-Master-Tracker, handled by the
BrickTracker operator); its code went live with the brick image rebuilt at
18:33:56 CET (execution record above). The hook path, timeout measurement
and secret staging still await the owner-gated job creation (gates below).
The webhook contract mirrors santa's: origin
`http://brick-tracker:5000` (the brick container itself — service/container
name `brick-tracker`, internal port 5000, verified 2026-12-20 from the app
compose, not assumed), over the shared `caddy_public` network zerobyte and
brick-tracker are already on (the santa precedent: required shared network —
no `extra_hosts`, no new network). `WEBHOOK_TIMEOUT=60` stays (upstream
default; re-measure against the real snapshot before relying on it — santa's
ran in 25 ms). The hook secret will be staged app-side (santa precedent:
OpenBao KV under the app's prod path, delivered by the app's entrypoint;
the exact path/field follows the endpoint code now live in the brick
image, rebuilt 18:33:56 CET) and
injected into the job header via the approved secret-handling flow — never
into git, compose, provisioning.json or logs (zerobyte stores hook header
values as plaintext).

**Warning — no prod brick backup job until the owner gates below pass.**
A plain file copy of the live SQLite `brick.db` is
NOT application-consistent (transactions can sit only in the WAL; a torn
state is possible). The public Caddy fallback is not approved either — the
brick endpoint is internal-only by contract.

### Decided-but-not-created job/schedule (UI/API-managed — not file-provisionable in v0.46.0)

Recorded decisions, to be created only at the owner-gated job-creation
stage — **no brick job or schedule exists today** (zerobyte v0.46.0
file-provisions repositories and volumes only):

- **Cadence:** nightly 03:40 Europe/Paris (`40 03 * * *`, tz Europe/Paris —
  the santa job's slot, staggered from openbao's 03:10).
- **Retention:** `keepLast 10`.
- **Include:** `/brick-snapshot.db` (the webhook's atomic snapshot artifact;
  `/brick-data/brick-snapshot.db` in the container) and `/uploads`
  (`/brick-data/uploads`) — paths relative to the volume mount.
- **Exclude:** the live `brick.db`, `brick.db-wal`, `brick.db-shm`
  (`/brick-data/brick.db*`) — never app-consistent, never snapshotted
  directly.
- **Not fixed by the decision:** retries (creation follows the santa
  precedent `maxRetries 2` / `retryDelay 15` unless the owner says
  otherwise) and the hook path (decided from the endpoint code now live in
  the brick image; it is a job-level setting at creation time).
- **Creation channel:** the zerobyte UI remains a valid manual owner
  option; any API-based flow needs a fresh owner-approved credential — the
  temporary zerobyte admin key used for the santa and OpenBao rollouts is
  pending owner revocation and **is not available** for this.

### Owner gates (in order)

1. **PR merge — DONE 2026-12-20:** PR #21 merged as `6a96ccf`; the
   desired state is on main (the merge only file-synced the Backups project
   files, nothing applied).
2. **Brick policy change + data migration — DONE 2026-12-20:** the
   canonical bind→volume swap merged as Brick-Master-Tracker PR #22
   (`c89178b4`) and the brick Arcane project runs it live (owner-approved
   redeploys 18:26/18:33 CET); the execution record lives in the "Brick
   migration executed" block above and, as the evidence record of record,
   in the app-factory manifest (`apps/brick/app.json` →
   `operations.backup`); the canonical compose switch is Brick-Master-Tracker
   PR #22 (`c89178b`, live).
3. **Backups manual redeploy — DONE 2026-12-20T18:34:35 CET:** the
   owner-approved redeploy recreated zerobyte with the `/brick-data:ro`
   mount, the brick origin in `WEBHOOK_ALLOWED_ORIGINS`, repository
   `brick-in-pi` restic-initialized (`brick/config` 200) and all 4
   repositories + 4 volumes synchronized at startup — the merged desired
   state is the running state (see the section top).
4. **zerobyte job creation** (UI/API): the decided schedule above, the
   pre-backup webhook with bearer auth (the endpoint code is live in the
   brick image since 18:33:56 CET; hook path and secret staging follow the
   consistency-method section), secret staged and injected via the
   approved flow.
5. **First snapshot:** manual Backup-now run; verify the snapshot contains
   only `/brick-snapshot.db` + `/uploads` — no live DB/WAL/SHM.
6. **Scratch restore rehearsal:** restore into an empty temp volume,
   `PRAGMA integrity_check` ok before boot, `/api/healthz` 200 on a scratch
   container, prod untouched; only then is `rehearsed: true` claimable.
7. **Discord warning/failure assignment:** assign the existing destination
   id 1 (warning+failure on, start/success silent, santa pattern) to the
   brick schedule; test + read-back verification recorded at the time.

### ReverseProxy verification (no Caddy change made here)

Brick's public routes were verified read-only in `ReverseProxy/Caddyfile`:
`:8090` → `brick-tracker:5000` (brick prod,
https://brique.patates.club per the brick manifest, which re-verified the
route and the prod health endpoint live on 2026-12-20 — the site comment
still says "BRICK TRACKER DEVELOPMENT", a stale label) and `:8089` →
`brick-tracker-preprod:5173` (preprod). Both are catch-all `reverse_proxy`
routes with no path filters. **No public 404 block is added here:** unlike
santa — whose hook answered on the public sites and needed the PR #12
block — the brick snapshot endpoint is internal-only by contract, so the
approved caller is direct zerobyte → `brick-tracker:5000` traffic on
`caddy_public`, bypassing Caddy entirely. Flagged, not changed: because the
public sites pass every path through, any hook path on the app becomes
publicly reachable through `:8090` (subject to the app's own bearer
auth and its internal-only design) now that the endpoint code is live in
the brick image (rebuilt 18:33:56 CET) —
exactly the santa situation that ended in a Caddy block. If the brick
operator's endpoint turns out publicly reachable against its contract, a
follow-up ReverseProxy PR is the owner's call; no Caddy change has been
made here. Second read-only observation: the checked-in
`ReverseProxy/cloudflared/config.yml` routes `brique.patates.club` →
`caddy:8088`, a port with no Caddyfile site — but the tunnel runs
`--token` (dashboard-managed ingress) and the same file omits santa's
public hostname entirely while santa's public site is verified live, so the
file is stale relative to the real ingress, not evidence of a broken brick
route (the manifest's live verification of `:8090` and the prod health
endpoint stands); recorded here as drift for the ReverseProxy owner, not
changed.

## Places entries (desired state: UPDATE of the existing UI-managed schedule — NOT applied; owner gates below)

Places already has UI-managed backup coverage — created in the zerobyte
UI, absent from `provisioning.json` by design (the 9-UI-managed-resources
rule above): volume `places` (backend `directory`, path `/places-data`)
backed by the read-only compose mount of the external volume
`places_places-data` (owned by the places stack; confirmed in
`compose.yaml`: `- places_places-data:/places-data:ro`, plus the
`external: true` volumes entry — zerobyte never creates or writes it),
repository `places-in-pi` (backend `rest`,
`http://192.168.1.121:8000`, path `places` — never `places-data`), and
schedule id 5 `places-backup-to-pi`: cron `15 03 * * *` Europe/Paris,
`keepLast 10`, currently including the live `/app.db`, `/app.db-shm` and
`/app.db-wal` as one crash-consistent set (the app repo's `hermes.yaml`
documents the same contract). Nothing below changes any of that at
runtime — this section records the **decided-but-unapplied** update.

The owner ruled (item 65) that Places follows the santa/brick backup
pattern, so the schedule is to be updated to the app-consistent snapshot
method the santa rollout proved (zerobyte's fail-closed pre-backup
webhook triggers the app's snapshot endpoint; any failure stops the
backup before restic runs). Desired state for schedule id 5
`places-backup-to-pi` — **not applied, no live zerobyte change made**:

- **Cadence — confirmed (owner, item 65):** the schedule **keeps** the
  existing `15 03 * * *` Europe/Paris (03:15) — no move to the santa
  job's `40 03 * * *` slot (openbao runs 03:10, santa 03:40; the owner
  answered the keep-vs-align question with "keep").
- **Retention:** `keepLast 10` (unchanged).
- **Include:** ONLY the staging snapshot artifact `/app-snapshot.db`
  (relative to `/places-data`) — the webhook's atomic snapshot artifact,
  santa pattern. **Confirmed contract** (nyancol/1001-restaurants PR #78,
  branch `feat/backup-snapshot-hook`): the endpoint writes
  `/data/app-snapshot.db` inside the places container, which is
  `/app-snapshot.db` at the root of zerobyte's read-only `/places-data`
  mount — exactly the expected shape recorded when this section was
  written. Places has **no media/uploads content**, so the include set is
  the snapshot file alone (unlike santa, which also includes `/ads`).
- **Exclude:** the live `/app.db`, `/app.db-wal`, `/app.db-shm`
  (`/places-data/app.db*`) — a plain file copy of a live SQLite database
  is NOT application-consistent (transactions can sit only in the WAL);
  never snapshotted directly, exactly the santa rule.
- **Pre-backup webhook:** `POST http://places:5173/api/v1/backup/snapshot`
  with `Authorization: Bearer` — origin verified 2026-12-20 from the app
  repo (nyancol/1001-restaurants origin/main): prod `compose.yaml`
  service `places` with the container `PORT` equal to its Caddy target
  (`places:5173`) per the app's ops spec and `hermes.yaml`
  (`port_assertion: container_PORT_equals_caddy_target_no_host_publish`;
  the compose `PORT` default of 3000 is overridden in prod — verified,
  not assumed), then **confirmed against the live container** by a
  read-only `docker inspect` of prod (PORT=5173, HOST=0.0.0.0, network
  alias `places` on `caddy_public`) after the app worker's initial
  `http://places:3000` report was settled — `http://places:5173` stands.
  Zerobyte and places already share `caddy_public` (the
  santa precedent: required shared network), so no `extra_hosts` or new
  network is needed. The secret is staged app-side in OpenBao
  `secret/places/prod/backup` (santa pattern: KV version 1, field
  `hook_secret`; exact field name follows the endpoint contract when it
  lands) and injected into the job header via the approved
  secret-handling flow — never into git, compose, provisioning.json or
  logs (zerobyte stores hook header values as plaintext).
- **Retries:** `maxRetries 2` / `retryDelay 15` (santa precedent).
- `WEBHOOK_TIMEOUT=60` stays (upstream default; re-measure against the
  real snapshot before relying on it — santa's ran in 25 ms).
- The preprod preview volume (`places-preprod_places-preprod-data`) stays
  **not backed up** — disposable, reseedable preview slot, never a
  restore source or target for prod (the app repo's `hermes.yaml`
  excludes it too).

How the update happens: **jobs/schedules are UI/API-managed in zerobyte
v0.46.0** (not provisioning-file-supported), so this is deliberately NOT
a `provisioning.json` change. The channel is **decided (owner, item
65)**: a **fresh short-lived zerobyte API key** — the owner stages it in
OpenBao, the coordinator updates the job via the zerobyte API and
verifies by read-back, and the owner revokes the key afterwards (the
santa/brick one-key pattern). The temporary zerobyte admin key used for
the santa and OpenBao rollouts was **revoked 2026-12-20** and is NOT
available for this — a fresh one is required (its santa-section record
below is updated to match).

The webhook origin env is already prepared as desired state in
`compose.yaml`: `WEBHOOK_ALLOWED_ORIGINS` gains `http://places:5173` —
applied only by an explicit owner-approved Backups redeploy
(`redeployPolicy=never`: a merge file-syncs only, no redeploy; verified
files-only behavior for this project). The matching public-side Caddy 404
block on both places sites is proposed in this same PR
(`ReverseProxy/PLACES-HOOK-BLOCK.md`, santa PR #12 / brick PR #22
pattern) and must be **live** — a forceRecreate redeploy, not just a
merge — before the app endpoint activates.

### Owner gates (in order)

1. **This PR merges** — files only, nothing applies (Backups
   `redeployPolicy=never` is verified files-only; the places Arcane
   project's redeploy behavior is NOT files-only-verified, so every
   redeploy anywhere in this rollout stays an explicit owner step).
2. **ReverseProxy forceRecreate redeploy** (owner-approved): a merge does
   not make the Caddy block live — the santa rollout showed a default
   redeploy did NOT recreate Caddy (bind-mounted config, compose config
   unchanged); the santa block went live only through forceRecreate.
3. **Live block verification:** public zero-byte 404 for
   `/api/v1/backup/snapshot` including the `?x=1` variant on both places
   sites (`:8092`, `:8093`), other paths still proxied.
4. **App endpoint ordering:** the app-side endpoint PR
   (nyancol/1001-restaurants) activates (merge/deploy/enable) only after
   gate 3 passes — the block must be live before the hook path exists.
5. **Backups manual redeploy** (owner-approved): lands
   `http://places:5173` in the running `WEBHOOK_ALLOWED_ORIGINS` — the
   merge itself only file-syncs.
6. **Update channel — DECIDED (owner, item 65):** a fresh short-lived
   zerobyte API key — the owner stages it in OpenBao, the coordinator
   updates the job via the zerobyte API and verifies by read-back, the
   owner revokes it afterwards (santa/brick one-key pattern). The
   santa-rollout admin key was revoked 2026-12-20 and is not available,
   so the fresh key is required.
7. **Schedule time — DECIDED (owner, item 65):** the job **keeps**
   `15 03 * * *` Europe/Paris (03:15), `keepLast 10` unchanged — no
   03:40 realignment.
8. **Staging path — CONFIRMED (1001-restaurants PR #78 contract):** the
   endpoint writes `/data/app-snapshot.db` (== `/app-snapshot.db` at the
   `/places-data` mount root); the include set is that snapshot file
   alone — places has no media/uploads — with the live
   `app.db`/`-wal`/`-shm` excluded. No further path reconciliation is
   pending.
9. **Schedule update executed** (id 5 `places-backup-to-pi`) exactly as
   decided, with read-back verification recorded at the time; verify the
   schedule's Discord warning/failure assignment then (destination id 1,
   santa pattern — not assumed here).
10. **First snapshot:** manual Backup-now run; verify the snapshot
    contains only the staging artifact — no live `app.db`/`-wal`/`-shm`.
11. **Scratch restore rehearsal:** restore into an empty temp volume,
    `PRAGMA integrity_check` ok, `/api/health` db ok on a scratch
    container, prod untouched — santa precedent; only then is
    `rehearsed: true` claimable.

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
  (path `secret-santa` on the same server), and the brick repository
  followed it too at the 2026-12-20T18:34:35 CET apply (path `brick`,
  restic-initialized, `brick/config` 200).
- Rollback: remove the `PROVISIONING_PATH` environment line and the
  `./provisioning.json` mount from `compose.yaml`, redeploy. Never delete
  zerobyte rows, resources or data to roll back.
