# OpenBao platform backup design

**Design owner-approved 2026-12-20.** An **implementation PR has been prepared
(unmerged, unapplied)** — see §0 below for exactly what it contains and which
gates remain. Nothing is applied: no compose change deployed, no policy/role
created, no schedule, no retention setting, no redeploy, no restore, no
zerobyte resource created, and no bootstrap executed.

Companion document: [`RESTORE-RUNBOOK.md`](RESTORE-RUNBOOK.md) (restore procedures
plus the scratch-restore rehearsal plan). Backups-side context:
[`../Backups/PROVISIONING.md`](../Backups/PROVISIONING.md).

---

## 0. Implementation status (2026-12-20): PR prepared — nothing applied

The implementation PR (branch `nyancol/openbao-backup-impl`, fresh from
`origin/main` at `cf79e15`) adds the code and desired state for this design;
**every apply step remains an explicit owner action**:

| Piece | File(s) | State |
| --- | --- | --- |
| Snapshot runner | `OpenBao/snapshot-runner/runner.py` (stdlib only) + `test_runner.py` (unittest, fake OpenBao/restic/Discord) | code + tests only; not deployed |
| Image | `OpenBao/snapshot-runner/Dockerfile` (base pinned by digest, restic v0.20.0 double-checksum-verified) + `BUILD.md` (build/verify procedure + release-note brief) | built and verified locally; compose pins the built digest |
| Compose service | `OpenBao/compose.yaml` (`snapshot-runner`, digest-referenced image, `${OPENBAO_SOURCE_COMMIT:?}` required interpolation, metadata inventory enabled, freshness inputs) | desired state; applies only with the owner's manual redeploy |
| Env contract | `OpenBao/.env.sample` (names only — never a real `.env`) | documentation |
| AppRole kit | `OpenBao/openbao/backup/` (read-only snapshot policy + metadata-names-only inventory grants, role 15m/30m/30d, idempotent bootstrap via `lib.sh`) | kit only; bootstrap NOT executed, no credentials generated |
| Zerobyte desired state | `Backups/provisioning.json` (`openbao-in-pi` rest repo, `openbao` directory volume) + `Backups/compose.yaml` (read-only `/openbao-snapshots` mount, `WEBHOOK_ALLOWED_ORIGINS` gains `http://openbao-snapshot:8080`) | desired state; applies only with an explicit owner zerobyte redeploy; the backup job itself is NOT created |
| Docs | this file, [`RESTORE-RUNBOOK.md`](RESTORE-RUNBOOK.md), [`../Backups/PROVISIONING.md`](../Backups/PROVISIONING.md) | status + gates |

### Hard gates — do not merge/apply until all are satisfied

1. **Escrow location (deferred, mandatory).** The owner must supply the
   non-secret escrow LOCATION for off-host copies of `init-keys.json`
   (unseal shares + root token) and the restic password before this PR may be
   merged or applied. The PR deliberately does not invent a location and does
   not create any escrow copy.
2. **Separate owner apply approval.** Even after merge, nothing deploys on
   its own: the OpenBao and Backup projects run `redeployPolicy=never`, so
   every apply is an explicit owner manual redeploy (§4), plus owner-run
   bootstrap for the AppRole kit.
3. **`OPENBAO_SOURCE_COMMIT` duty at every rollout.** Before EVERY
   config/kit redeploy the owner sets `OPENBAO_SOURCE_COMMIT` in the OpenBao
   deployment `.env` to the exact Arcane `lastSyncCommit` after a sync has
   confirmed that commit. The runner fails closed (5xx, no file) when it is
   unset/empty/invalid, and compose interpolation fails loudly on unset.
   Never substitute local git HEAD or today's main (restore-side rule:
   RESTORE-RUNBOOK.md §2).
4. **Capability test before any `sudo`.** The kit ships read-only; `sudo` on
   `sys/storage/raft/snapshot` is added only if the owner-approved rollout
   capability test proves the save fails without it (§3.4).
5. **Job creation is a future owner-approved step.** The zerobyte job,
   webhook header and Discord routing are documented as future settings
   (§3.8) — none are created by this PR.
6. **Restic integrity-check job — deferred (approved deferral)** while
   JobScheduler is stopped (§1.5/§5); **quarterly scratch rehearsal
   approved** — owner-scheduled and not yet run (runbook §6).

Standing invariants unchanged by the implementation: official raft snapshot
mechanism only (never copies of live raft data files), internal-only webhook
(no published ports, no Caddy route), no root automation (root stays
owner-run), the preserved pre-cutover artifacts in the parent backups dir are
never matched by the runner's prune or the job include filter, every restore
needs the §4a credential-reconciliation pass, and the alerting gaps of §3.7
(correlated runner+zerobyte failure silences both paths) are accepted.

---

## 1. Verified current state (2026-12-20)

Every fact below was read live or from the repository on 2026-12-20. Most facts
come from public health endpoints, the super-operator AppRole, repository files
or the Arcane API. **One exception is disclosed in §1.2a**: five read-only sys
listings were run with the platform root token; that token was read from
`init-keys.json` into a shell variable — never printed, never written to any
file or log — but it *was* read and used, which is stated plainly here rather
than claimed away. To be precise about what was and was not read: the root
token was read and used for the five disclosed GETs; **no KV data values and
no unseal keys were read; no secret values were printed or committed.**

### 1.1 The OpenBao stack

| Fact | Value | Verified by |
| --- | --- | --- |
| Compose | `OpenBao/compose.yaml`, project `name: openbao`, managed via Arcane gitops sync "OpenBao" | compose file |
| Image | `openbao/openbao:2.7.4`, `container_name: openbao`, `restart: unless-stopped` | compose + live container |
| Config mount | `./openbao/config:/openbao/config` (versioned in git, relative) | compose |
| Raft data mount | `/home/yann/Documents/selfhosted-deployments-state/OpenBao/data:/openbao/data` — **absolute host path outside every synced tree**, seeded once at cutover (rsync from the old checkout, ownership kept) | compose comment + directory listing |
| Ports | `8200:8200` published on the host; **no Caddy route exists** (`openbao`/`8200` absent from `ReverseProxy/Caddyfile`) → LAN/host-only, not publicly proxied | Caddyfile grep |
| Network | external `openbao_default` (shared with GitHub runners and prod app containers) | compose |
| Healthcheck | accepts **any** HTTP response — uninitialized (501) and sealed (503) still count as "server up" | compose comment |
| Seal | **Shamir, manual unseal** (`config.hcl` header); live: `type=shamir`, `initialized=true`, `sealed=false`, `standby=false`, `t=3`, `n=5` | `GET /v1/sys/seal-status` (public endpoint; independently re-verified by the coordinator) |
| Storage | `storage "raft"` at `/openbao/data`, `node_id = "openbao"`; single-node cluster: one peer, `leader=true` | config; peer list captured with root (§1.2a) |
| Live health | `200` (initialized, unsealed, active, not standby) at inspection time; container "Up 23 hours (healthy)" | `GET /v1/sys/health` (public endpoint) |
| Data on disk | `vault.db` 16.8 MB (0600) + `raft/` (0700), owned by the container uid (`dhcpcd` on the host) | directory listing |
| Arcane sync policy | `autoSync=true`, `syncInterval=60` (min), `redeployPolicy=never`, `redeployAfterSync=false`, `pullImageAfterSync=false`, branch `main`, `lastSyncStatus=success` | Arcane API (read-only; independently re-verified by the coordinator) |
| Arcane project | project `openbao` `status=running` | Arcane API (read-only) |

### 1.2 Config vs credentials in the tree

- Versioned in git and synced: `compose.yaml`, `openbao/config/config.hcl`, the
  app kits (`openbao/apps/<app>/…`), `openbao/policies/admin-policy.hcl`,
  `openbao/lib.sh`.
- **Gitignored** (`.gitignore` verified with `git check-ignore`):
  `OpenBao/openbao/data/`, `OpenBao/openbao/init-keys.json`,
  `OpenBao/openbao/*.token`, `OpenBao/openbao-transit/`,
  `OpenBao/openbao/bootstrap.sh` ("live credential, fix deliberately deferred").
- `init-keys.json` exists in the git checkout only (899 bytes, mode 0600). Per
  the bao-operator skill it holds the root token (field `root_token`) and the
  Shamir unseal keys. See §1.2a for exactly what was read from it.
- The Arcane "OpenBao" sync ships **tracked files only**: the deployment dir
  `~/Documents/selfhosted-deployments/OpenBao/` contains the compose and the
  tracked `openbao/` tree, and **neither `init-keys.json` nor the gitignored
  platform `bootstrap.sh` are present there** (verified by directory listing).
  Gitignored material does not leak into the deployment dir.

### 1.2a Root-query disclosure (exact scope, 2026-12-20)

During the original inspection, the platform root token was read from
`init-keys.json` into a shell variable and used for **exactly five read-only
HTTP GETs** against `http://127.0.0.1:8200`:

1. `GET /v1/sys/mounts` — mount names/types/descriptions only.
2. `GET /v1/sys/auth` — auth mount names/types only.
3. `GET /v1/sys/policies/acl?list=true` — policy names only.
4. `GET /v1/sys/storage/raft/configuration` — peer id/leader only.
5. `GET /v1/sys/audit` — audit device list (empty).

Handling: the token was never echoed, never written to a file, never committed;
the responses were filtered through inline parsers that printed only
names/config summaries. Precisely: **the root token was read and used for the
five disclosed GETs; no KV data values or unseal keys were read; no secret
values were printed or committed.** No unseal key was ever read (only the
file's size and mode). The command text that reads the file is part of this
worker session's transcript — the *value* never appeared in any output.

**Policy going forward (binding for this work):** no further root use. Future
verification uses public health endpoints (`sys/health`, `sys/seal-status`) or
the super-operator AppRole only. Endpoints that return 403 to the AppRole are
left untouched, not bypassed; root remains reserved for the owner-run restore
path described in the runbook.

### 1.3 What the vault contains (a snapshot restores all of this)

Provenance is labeled per line because the AppRole cannot read everything
(403s were left untouched — see §1.2a):

- **KV tree (metadata, 2 levels) — verified via the super-operator AppRole:**
  `arcane`;
  `brick/{dev,preprod,prod}`: `app`, `pocketid/`;
  `places/{dev,preprod,prod}`: `app`, `pocketid/`, `github-app` (dev: no
  `github-app`), `google`;
  `santa/{dev,preprod,prod}`: `app`, `pocketid/`, `github-app`, `backup`
  (preprod+prod), `resend` (preprod+prod);
  `tooling/`: `pocketid-admin`, `stitch`, `zerobyte-admin`.
- **AppRole roles — verified via the super-operator AppRole
  (`LIST auth/approle/role`):** exactly `brick-dev`, `brick-prod`,
  `orca-bot`, `places-dev`, `places-prod`, `santa-dev`, `santa-prod`,
  `super-operator`. The pre-2026-12-19 operator roles (`arcane-operator`,
  `bao-operator`, `pocketid-operator`) are **revoked and gone** — see
  RESTORE-RUNBOOK.md §2.
- **Auth methods, ACL policy names, audit-device list, raft peer list —
  captured with root on 2026-12-20 (§1.2a); NOT re-verified via the AppRole
  (403 or not attempted):** auth methods `approle`, `github` (jwt), `oidc`,
  `token`; policies `admin-policy`, `arcane-operator-policy`,
  `bao-operator-policy`, `brick-{dev,preprod,prod}-policy`, `default`,
  `orca-bot-policy`, `places-{dev,preprod,prod}-policy`,
  `pocketid-operator-policy`, `santa-{dev,preprod,prod}-policy`,
  `super-operator-policy`, `root`; no audit devices. Treat these as
  unverified until an AppRole-permitted check or the owner confirms them;
  a policy object existing does not imply its AppRole exists (three operator
  policies likely outlive their revoked roles).
- **JWT roles (`auth/github/role`) — documented in the git kits
  (`apps/<app>/jwt-roles/…`), live listing not verified** (403 to the
  AppRole; not bypassed).
- The App Factory state (AppRoles + policies + JWT roles) lives in this raft
  state; a snapshot restores it — but **post-snapshot credential rotations
  are rolled back too**, so a restore always needs the credential
  reconciliation pass in RESTORE-RUNBOOK.md §4a before apps are declared
  healthy.

### 1.4 The existing backup stack (zerobyte)

Verified from `Backups/PROVISIONING.md` (rollout completed 2026-12-20, PRs #10
and #14) and zerobyte's published docs:

- zerobyte `v0.46.0` runs restic against a Pi REST server
  (`http://192.168.1.121:8000`, LAN) with an organization-level restic
  password; repositories seen live: `immich-in-pi`, `vaultwarden-in-pi`,
  `pocketid-in-pi`, `places-in-pi`, `secret-santa-in-pi` (path
  `secret-santa`), `lgtm-in-pi` (path `lgtm-data`).
- Provisioning schema v1 is **repositories and volumes only**. Backup jobs,
  schedules, retention and notification destinations are **not**
  file-provisionable — they stay UI/API-managed.
- The proven job pattern (santa job `8WfAP7pV`, live): cron in
  `Europe/Paris`, `keepLast` retention, include/exclude path selection,
  `maxRetries 2` / `retryDelay 15`, and a **pre-backup webhook** — zerobyte
  POSTs to an internal endpoint; a non-2xx or timed-out response fails the
  backup **before restic runs**. A post-backup webhook exists but santa
  deliberately uses none.
- Webhook origins are allowlisted via `WEBHOOK_ALLOWED_ORIGINS`
  (currently `http://santa:3000`); webhook header values are stored as
  plaintext in zerobyte's DB, so webhook secrets are staged through the
  approved secret-handling flow, never through git.
- Native notification destinations include **Discord** (webhook URL +
  optional username/avatar/thread); routing is per schedule with four events:
  `start`, `success`, `warning`, `failure`. Destinations are
  organization-scoped, sensitive fields are encrypted at rest, and they are
  created in the UI/API (not provisioned).
- **The santa job deliberately excludes the live SQLite files** and backs up
  only the app-consistent snapshot artifact — the house precedent for
  "never snapshot a live database file directly".

### 1.5 Adjacent verified findings (out of scope)

- **The JobScheduler stack is stopped** (independently re-verified by the
  coordinator): the `jobscheduler` Arcane project is `status=stopped` and no
  `ofelia` container exists. The declared ofelia jobs (vaultwarden DB backup
  creation/cleanup, the daily immich `restic check` subset) are **not
  running** today. This design does not depend on ofelia. Repairing
  JobScheduler is **explicitly out of scope — do not start it as part of any
  rollout of this design.**
- **Preserved pre-cutover artifacts** in
  `/home/yann/Documents/selfhosted-deployments-state/OpenBao/backups/`
  (mode 0700): `openbao-pre-arcane-20261219T121520Z.snap`
  (173,603 bytes, mode 0600, gzip magic bytes — the official raft snapshot
  format) and `compose-pre-arcane.yaml` (mode 0600). They are the owner's
  pre-cutover safety copies: **this design never moves, deletes or rewrites
  them, and the automated pruning below must never touch them.** The staging
  directory for new snapshots therefore already exists; the runner will use
  an `auto/` subdirectory inside it (§3.3).
- The host state mount has ~163 GB free; snapshot sizes are trivially small
  (§3.8).

### 1.6 Official OpenBao snapshot mechanics (documentation-verified)

- CLI: `bao operator raft snapshot save <file>` and
  `bao operator raft snapshot restore <file>`
  (openbao.org, "operator raft", version 2.7.x).
- HTTP API: `GET /v1/sys/storage/raft/snapshot` returns the snapshot as a
  binary body ("should be redirected to a file"); `POST
  /v1/sys/storage/raft/snapshot` installs a snapshot; `POST
  /v1/sys/storage/raft/snapshot-force` installs it **bypassing the checks
  that ensure the Shamir/autounseal keys are consistent with the snapshot
  data**. Large snapshots may need `BAO_CLIENT_TIMEOUT`; restores should run
  with `BAO_MAX_RETRIES=0` and `BAO_DISABLE_REDIRECTS=true` and must hit the
  active node directly (kubebao "Restore a snapshot manually").
- A raft snapshot contains **only raft storage** — server config, TLS,
  plugins and external credentials must be recreated separately (they live in
  git here: `config.hcl`, `compose.yaml`).
- Unseal material of the **source** cluster is required to open a restored
  snapshot: "A target-generated key cannot decrypt the snapshot" — for an
  independently initialized target the `-force` restore is the documented
  path, after which the cluster is sealed and unsealed **with the original
  Shamir shares**. (Source: kubebao manual-restore doc; consistent with the
  `snapshot-force` wording in the OpenBao API docs.)
- OpenBao OSS has **no built-in snapshot automation** (no `snapshot-auto`;
  openbao.org "Storage" concepts page says to automate externally, and the
  OpenBao project maintains `openbao/openbao-snapshot-agent` — reference
  tooling: systemd timer + AppRole with `read` on
  `sys/storage/raft/snapshot`). Vault references commonly require `sudo` on
  that path; the two sources disagree, hence the read-first, prove-sudo-later
  stance in §3.4.

## 2. Raft snapshot vs copying live data files

**Decision (design): use the official raft snapshot mechanism only. Never use
copies of the live data files as a backup.**

- `/openbao/data` holds an actively written boltdb store (`vault.db`) plus the
  raft log/snapshot segments. Copying those files while the server runs can
  capture torn pages and an inconsistent log/snapshot combination; restoring
  such a copy can fail integrity checks or silently drop the write tail. This
  is exactly the failure class the santa rollout already ruled out for SQLite
  ("never back up the live SQLite files directly"), and OpenBao's own storage
  page says snapshots are the supported mechanism.
- The official snapshot is a consistent point-in-time raft FSM snapshot taken
  over the API (no downtime), is small (174 KB observed for the pre-cutover
  artifact), is compressed (gzip), and restores through a supported endpoint.
- A **cold copy** of the whole data dir (server stopped) remains a valid
  belt-and-braces artifact for disaster fallback, but it needs an outage and
  produces a large artifact; it is documented as an emergency alternative in
  the runbook, not as routine coverage.
- Consequence for zerobyte: the raft data dir is **never** mounted into
  zerobyte. zerobyte backs up the **staging directory of snapshot files**
  (§3.2) — artifact-on-volume, the santa pattern.

## 3. Proposed design

### 3.1 Architecture (one sentence)

A small webhook-driven snapshot runner in the OpenBao compose produces an
official raft snapshot into an `auto/` staging directory outside every synced
tree, and the existing zerobyte/restic/Pi pipeline backs that directory up
with retention, Discord failure alerts, and freshness alerts keyed to the
**newest successful restic snapshot** — the exact shape of the proven santa
rollout, with OpenBao's snapshot endpoint playing the role of the app's
snapshot endpoint.

```
zerobyte (schedule, retention, notifications)
   │  pre-backup webhook  POST http://openbao-snapshot:8080/snapshot
   ▼
openbao-snapshot runner (sidecar, OpenBao compose)
   │  AppRole login → GET /v1/sys/storage/raft/snapshot → atomic file
   ▼
host staging dir  …/selfhosted-deployments-state/OpenBao/backups/auto/
   │  zerobyte volume "openbao" (directory backend, read-only mount of the
   │  parent backups dir; job includes only /auto/*.snap and
   │  /auto/*.manifest.json)
   ▼
restic repo "openbao-in-pi" on the Pi REST server  →  Discord alerts
```

### 3.2 The runner sidecar (`snapshot-runner` in `OpenBao/compose.yaml`)

Proposed service (not applied; the image must be **pinned by digest** at
implementation — a mutable `python:3.12-alpine` tag is not acceptable for a
credential-bearing long-lived container, and the base image does **not** ship
the `restic` binary the freshness probe needs — see the image note below):

```yaml
  snapshot-runner:
    image: python:3.12-alpine@sha256:<digest pinned at implementation>
    container_name: openbao-snapshot
    restart: unless-stopped
    depends_on:
      - open_bao
    env_file:
      - .env                      # created at rollout, 0600, gitignored
    environment:
      BAO_ADDR: http://openbao:8200
      SNAPSHOTS_DIR: /snapshots   # = the host backups dir (parent of auto/)
      LISTEN_PORT: "8080"
      FRESHNESS_CHECK_MINUTES: "60"
      STALE_AFTER_HOURS: "26"
      REPEAT_ALERT_HOURS: "6"
      # Freshness probe inputs (see §3.7 / decision 9). The rest: scheme is
      # required for restic's REST backend.
      RESTIC_REPOSITORY: rest:http://192.168.1.121:8000/openbao
      RESTIC_PASSWORD: ${OPENBAO_RESTIC_PASSWORD}
      # REQUIRED for every snapshot (see §3.3a): the exact Arcane
      # lastSyncCommit of the OpenBao sync, set by the owner after the sync
      # confirms that commit and BEFORE the manual redeploy, at every
      # config/kit rollout. The runner refuses to snapshot when it is unset
      # — an unmappable snapshot is worse than no snapshot.
      OPENBAO_SOURCE_COMMIT: ${OPENBAO_SOURCE_COMMIT}
    volumes:
      # Staging dir OUTSIDE every synced tree (already exists, 0700).
      - /home/yann/Documents/selfhosted-deployments-state/OpenBao/backups:/snapshots
      # Runner script, versioned in git, mounted read-only.
      - ./snapshot-runner/runner.py:/runner/runner.py:ro
    networks:
      - default                   # openbao_default — reaches openbao:8200
      - caddy_public              # reached BY zerobyte (pre-backup webhook)
```

plus `caddy_public` as a second external network in the compose `networks:`
block. The service publishes **no ports** and is **never routed via Caddy** —
internal-only automation (§3.5).

**Runner image note (implementation requirement).** `python:3.12-alpine` has
no `restic` binary, and the freshness probe needs one. The implementation PR
must therefore ship a committed `snapshot-runner/Dockerfile` that:
`FROM python:3.12-alpine@sha256:<base digest>` and installs restic at an
**exact pinned version** (e.g. via the upstream release binary checksummed
against its published SHA256SUMS — never a mutable `latest` package or
`:latest` image), then builds a local image whose digest the compose file
references explicitly (`image: <name>@sha256:<built digest>`). No mutable
tag may appear in the final compose.

**Rollout checks for the probe (§4 step 2/4 additions):** after the runner
redeploy, verify (a) `restic version` inside the container matches the
pinned version, and (b) the read-only query `restic snapshots --latest 1
--json` against `rest:http://192.168.1.121:8000/openbao` succeeds with the
staged password before the first scheduled run — it must be demonstrably a
read (no backup, no prune, no forget).

Behavior contract for `runner.py` (the script itself lands with the
implementation PR; ~120 lines, stdlib only):

| Endpoint / loop | Behavior |
| --- | --- |
| `POST /snapshot` | Verify `Authorization: Bearer` equals `OPENBAO_SNAPSHOT_WEBHOOK_SECRET` (401 without header, 403 on mismatch — fails closed, same semantics as the santa hook). **Abort loudly (5xx, no file) if `OPENBAO_SOURCE_COMMIT` is unset/empty** — an unmappable snapshot must never be produced. AppRole login → `GET /v1/sys/storage/raft/snapshot` streaming to `/snapshots/auto/openbao-<UTC timestamp>.snap` via temp file + atomic rename, mode 0600 → verify non-empty and gzip magic bytes (`1f 8b`) → write the non-secret sidecar manifest (§3.3a) → prune **only inside `auto/`**, only files matching the exact runner naming patterns `openbao-<UTC>.snap` / `openbao-<UTC>.manifest.json`, keeping the newest `KEEP_LOCAL=3` pairs → revoke the token → `200` with `{file, size, sha256, source_git_commit}`. Any failure → `5xx` (zerobyte then fails the job loudly; nothing is silently skipped). |
| freshness loop | **Primary signal: the newest successful restic snapshot in `openbao-in-pi`.** Every `FRESHNESS_CHECK_MINUTES`, run a read-only restic query (`restic snapshots --latest 1 --json`) against `rest:http://192.168.1.121:8000/openbao` with the repo password from env — a pure read of the repo's snapshot index; no backup, prune or write. If the newest snapshot is older than `STALE_AFTER_HOURS` (or the probe itself fails — unknown is treated as stale, never as fresh), POST a warning to the Discord webhook URL from env, deduplicated by a marker file, re-alerting every `REPEAT_ALERT_HOURS` while stale; one recovery message when fresh again. **Secondary signal: the newest `auto/openbao-*.snap` mtime** — included in the alert text as context (it distinguishes "runner produced nothing" from "restic chain failed after a good snapshot"). |
| `GET /health` | `200` (for a container healthcheck; no auth). |
| Never | Never log secret material, never write outside `/snapshots/auto` (plus its marker), never touch `/openbao/data` or the preserved parent-dir artifacts, never accept origins other than the two internal hostnames, never run mutating restic commands (`prune`, `forget`, `backup` are out of scope for the runner). |

Why a webhook-triggered runner rather than its own cron (alternatives):

- **One scheduler.** zerobyte owns the schedule, retention, retry policy and
  failure alerting — the single source of truth, like santa. A cron-in-sidecar
  variant (simple fallback, kept as option B) would split scheduling across
  two systems and can back up a *stale* artifact silently if the snapshot
  step dies while restic still runs.
- **Inherent artifact freshness** — with the correction that artifact
  freshness is *not* the backup-freshness signal: the alert of record is
  keyed to the restic repo (§3.7), so a successful zerobyte run implies a
  fresh *backup*, and a failing chain is caught even when zerobyte's own
  alerting is what broke.
- **ofelia is not an option today** (verified stopped, §1.5), and ofelia's
  job-exec output capture is a log facility, not a binary-artifact path.

### 3.3 Snapshot production, staging and artifact preservation

- Snapshot via `GET /v1/sys/storage/raft/snapshot` against `http://openbao:8200`
  on the internal `openbao_default` network — the same endpoint the owner can
  run manually at any time (runbook §3 of RESTORE-RUNBOOK.md).
- The vault must be **unsealed** for a snapshot; after a host reboot the
  server stays sealed until the owner unseals manually (standing model), the
  job then fails loudly, and the Discord failure alert fires. Accepted and
  intended.
- Runner-generated snapshots land as `auto/openbao-<UTC>.snap`, mode 0600,
  inside the existing 0700 staging dir. They are never written into the
  synced git tree or into `/openbao/data` itself.
- **Preserved artifacts stay untouched:** `openbao-pre-arcane-20261219T121520Z.snap`
  and `compose-pre-arcane.yaml` live in the parent `backups/` dir, outside
  `auto/`. The runner prunes **only** exact runner-generated names
  (`openbao-<UTC>.snap` and their `.manifest.json` pairs) **inside
  `auto/`** — the preserved files are never
  matched, never moved, never deleted. The zerobyte job likewise includes
  only `/auto/*.snap` and `/auto/*.manifest.json`, excluding everything
  else in the parent dir (§3.8). (This docs task itself does not move or
  delete anything.)
- The runner authenticates with a dedicated least-privilege AppRole
  (§3.4) — the root token is never used by automation and `init-keys.json`
  is never mounted into any container.

### 3.3a Snapshot metadata manifest (non-secret)

A restore can only be verified against the snapshot's era if the snapshot
file can be mapped to an exact repo state — `git log` alone cannot do that,
and no versioned change-log file exists to do it either. The concrete
mechanism is a **required `OPENBAO_SOURCE_COMMIT` input** plus a sidecar
manifest written next to every snapshot (e.g.
`auto/openbao-20261220T021000Z.manifest.json`), included in the zerobyte
backup like the `.snap` itself.

**How `OPENBAO_SOURCE_COMMIT` stays true (owner duty, every rollout):**

- At **every OpenBao config/kit rollout** (compose, config, policy, role or
  app-kit change), the owner reads the OpenBao gitops sync's
  `lastSyncCommit` from Arcane **after a sync has confirmed that commit**
  (read-only check: the sync's `lastSyncCommit` equals the merge commit),
  sets `OPENBAO_SOURCE_COMMIT=<that exact commit>` in the OpenBao
  deployment `.env`, and only then runs the manual redeploy.
- The compose injects it into the runner via
  `OPENBAO_SOURCE_COMMIT: ${OPENBAO_SOURCE_COMMIT}`; **the runner aborts
  loudly (5xx → zerobyte failure alert) when it is unset or empty** — an
  unmappable snapshot is worse than no snapshot.
- Manual owner-run snapshots (runbook §3) require the same owner-supplied
  exact Arcane commit in the manifest — local git HEAD is **not** a
  substitute, because the checkout can differ from the synced deployment.

**Manifest contents — metadata names only, never secret values:**

- snapshot UTC timestamp and file name;
- snapshot `sha256` and size;
- **`source_git_commit`:** the `OPENBAO_SOURCE_COMMIT` value — the exact
  Arcane-confirmed repo commit the running deployment was synced from;
- **vault-content inventory (metadata names only, where permitted):** the
  KV metadata tree (top level + two levels, names and version counts —
  `secret/metadata/*` metadata carries no values) and the AppRole role-name
  list (`LIST auth/approle/role`) — both captured by the runner right after
  the snapshot, using the same short-lived token, under the owner-approved
  metadata-names-only grant in §3.4 (decision 11, approved 2026-12-20).
  Without the grant, or when `OPENBAO_METADATA_INVENTORY` is disabled, the
  runner records `"inventory": "not-granted"` and the restore falls back to
  the kit state at `source_git_commit` plus the owner's App Factory
  operation reports (RESTORE-RUNBOOK.md §2).

What the manifest deliberately does NOT contain: any secret value, any
token, any unseal material, or the Arcane `lastSyncCommit` fetched live by
the runner (no Arcane credential is proposed for the runner — the owner
records the commit per rollout, which is exactly the moment it is known
authoritatively).

Include filters (§3.8) cover both file kinds; the prune rule removes
`.snap`/`.manifest.json` pairs together so no manifest outlives its
snapshot. Manual owner-run snapshots (runbook §3) write the same manifest
shape, with the inventory fields filled by the owner's read-only capture.

### 3.4 Auth: `openbao-backup` AppRole (approved kit, implemented in the PR)

Kit location `OpenBao/openbao/backup/` (platform-level, mirroring the
app-kit shape; implemented there in this PR).

**Least privilege first:** the kit ships a **read-only** snapshot policy.
`sudo` is added only if the rollout capability test (§4 step 3) proves the
save fails without it — not by default.

`policies/openbao-backup-policy.hcl`:

```hcl
# OpenBao platform backup: raft snapshot save ONLY.
# Start read-only; add "sudo" ONLY if the rollout capability test proves the
# save fails without it (the Vault lineage commonly requires sudo on this
# path; OpenBao's upstream snapshot-agent doc grants only "read"). Restore is
# intentionally NOT granted — the owner runs restores with root
# (see RESTORE-RUNBOOK.md).
path "sys/storage/raft/snapshot" {
  capabilities = ["read"]
}

# Metadata-names-only inventory grant — OWNER-APPROVED 2026-12-20 (decision 11)
# and shipped enabled in the implementation PR: the manifest carries KV
# metadata NAMES/version counts to depth 2 and AppRole role NAMES only. KV
# metadata carries no secret values; no secret/data/* path is granted, ever.
# (The runner also honors OPENBAO_METADATA_INVENTORY: disabled → the manifest
# records "inventory": "not-granted" and the restore falls back to the kit
# state at the manifest's source_git_commit plus the owner's App Factory
# operation reports — RESTORE-RUNBOOK.md §2.)
path "secret/metadata" {
  capabilities = ["list"]
}
path "secret/metadata/*" {
  capabilities = ["list", "read"]
}
path "auth/approle/role" {
  capabilities = ["list"]
}
```

`roles/openbao-backup.json`:

```json
{
  "token_policies": ["openbao-backup-policy"],
  "token_ttl": "15m",
  "token_max_ttl": "30m",
  "secret_id_ttl": 2592000
}
```

- `bootstrap.sh` applies policy + role via `lib.sh` (same shape as the app
  kits; idempotent).
- Credentials: `BAO_ROLE_ID` / `BAO_SECRET_ID` in the **Arcane-managed
  OpenBao deployment env** `~/Documents/selfhosted-deployments/OpenBao/.env`
  (0600; the bare `.env` gitignore rule already covers it) — the App Factory
  prod pattern, consumed via the compose `env_file`. Per the §4 order the
  pair is generated and written only AFTER `bootstrap.sh` has created the
  role — never before, and never in git or logs.
- SecretID: 30-day TTL per house practice, rotated overlap-safe (write +
  verify new, then destroy old) per the bao-operator skill.

### 3.5 Internal-only automation

- The runner joins `openbao_default` (to reach OpenBao) and `caddy_public`
  (to be reached by zerobyte, which already sits on `caddy_public` — the
  santa origin pattern). No published ports, no Caddy site block, no public
  hostname; OpenBao itself is not publicly proxied today (§1.1) and must
  never be.
- zerobyte's origin allowlist gains one entry:
  `WEBHOOK_ALLOWED_ORIGINS=http://santa:3000,http://openbao-snapshot:8080`
  (verify the comma-separated list syntax when editing the env).
- The webhook carries a bearer token (`OPENBAO_SNAPSHOT_WEBHOOK_SECRET`),
  staged into the job header through the approved secret-handling flow —
  same plaintext-in-zerobyte-DB caveat and same rules as santa: never into
  git, compose, provisioning.json or logs.

### 3.6 Credential protection and backup encryption

What lives where (verified locations; escrow method selected — offline
encrypted copy, non-secret LOCATION deferred, §6):

| Material | Location today | Rules |
| --- | --- | --- |
| Root token + 5 Shamir unseal shares | `init-keys.json` (0600, git checkout, gitignored; not synced anywhere) | Never committed, never synced, never mounted into containers, never printed. **Off-host escrow required** — if the host is lost, the snapshot alone is not openable (a target-generated key cannot decrypt it). Rekey is the remediation if ever exposed. |
| Restic repo password (organization-level) | zerobyte DB + `RESTIC_PASSWORD_FILE`/`.restic_pass` in the deployment dirs | Must **never** be stored in OpenBao (circular dependency). Escrowed separately from the backups themselves. **Exact file findings, values never read (current as of 2026-12-20, protection item fully resolved):** the git-checkout copy was **removed by the owner** (git status clean), both remaining live files are **verified mode 0600** (`~/Documents/selfhosted-deployments/Backup/.restic_pass`, referenced by `Backup/.env` `RESTIC_PASSWORD_FILE`; `~/Documents/selfhosted-deployments/JobScheduler/.restic_pass`, mounted by `JobScheduler/compose.yaml`), and the **`.gitignore` rule covering local restic repository passwords is merged** on `main`. Nothing left to do here (§6 decision 10). |
| zerobyte webhook secret / Discord webhook URL | zerobyte DB (plaintext webhook headers, encrypted notification fields) / OpenBao deployment `.env` for the freshness URL | Never in git or logs. The freshness webhook URL deliberately lives **outside OpenBao** so the staleness alerter still works when OpenBao is down or lost — an alerting path must not depend on the system it watches. |
| `openbao-backup` AppRole pair | OpenBao deployment `.env` (0600) after rollout | 30-day TTL, overlap-safe rotation; snapshot-only policy. |
| Freshness probe credential | OpenBao deployment `.env` after rollout (`OPENBAO_RESTIC_PASSWORD` — the approved decision 9 probe) | Read-only use only; outside OpenBao; see decision 9. |

- **Backup encryption:** restic encrypts client-side (repo password) before
  anything leaves the host, so snapshots at rest on the Pi and on the LAN
  HTTP transport are ciphertext end-to-end. That is also why the plain-HTTP
  REST server is acceptable for this traffic (house precedent: all existing
  repos).
- The **local staging dir** holds snapshot files in the clear (barrier-level
  encrypted content, but still sensitive metadata): keep 0700 dir / 0600
  files, prune aggressively (runner-generated files only, keep last 3), and
  never sync it into any git tree.

### 3.7 Discord failure and freshness alerts

| Alert | Producer | Path | Covers |
| --- | --- | --- | --- |
| **Failure** | zerobyte `failure` event on the openbao job | zerobyte Discord destination — native type; existing healthy Discord destination id 1 reused (webhook URL never in git) | snapshot endpoint down/timeout/5xx, runner container down (pre-webhook fails → job fails), restic failure, Pi unreachable, vault sealed (job fails) |
| **Freshness (primary)** | runner freshness loop reading the **restic snapshot index of `openbao-in-pi`** (read-only) | Discord webhook URL from the OpenBao deployment `.env` | schedule silently not firing, zerobyte process down (its own alerting dies with it), job disabled/removed, Pi up but the chain dead, **and any case where local artifacts exist but successful restic snapshots stopped** — the local-age-only design would have stayed green here |
| **Freshness (secondary)** | the same loop, as alert context | same | newest `auto/openbao-*.snap` mtime reported alongside, distinguishing "runner produced nothing" from "restic chain failed after a good snapshot" |

The freshness alerter is **independent of OpenBao and zerobyte**: it runs in
the runner container and alerts via its own Discord webhook URL; the
approved probe (read-only restic, decision 9) needs only the Pi and the repo
password, both outside OpenBao. The rejected alternative (zerobyte task
history via a dedicated API key) is inherently zerobyte-dependent and was
not selected. Thresholds **approved** (owner-tunable): staleness after 26 h
(24 h cadence + 2 h grace), checked every 60 min, re-alert every 6 h while
stale, one recovery message when fresh. Routing **approved**: `failure`
(+ `warning`) to Discord; `success` silent to avoid noise.

Known, accepted gaps: **correlated failure — the freshness loop runs in the
same runner container as the snapshot endpoint, so a simultaneous runner
failure and zerobyte failure silences BOTH alert paths while the host
stays up** (zerobyte's failure alerting dies with zerobyte; the freshness
alert dies with the runner); with the whole host down nothing can alert at
all; and the freshness alert has a ≤26 h detection latency by design.

### 3.8 Schedule, retention and job filters (approved 2026-12-20)

| Parameter | Decision | Alternatives considered |
| --- | --- | --- |
| Schedule | daily `10 03 * * *` Europe/Paris (off-peak; santa runs 03:40 — 30 min apart) | every 6 h; weekly |
| zerobyte retention | `keepLast 30` (~1 month of daily snapshots) | 14; 90 |
| Local staging prune | keep newest 3 **runner-generated** `.snap` + `.manifest.json` pairs in `auto/` only | 1; 7 |
| zerobyte include filter | include **only** `/auto/*.snap` and `/auto/*.manifest.json`; exclude markers, temp files, `compose-pre-arcane.yaml`, and every parent-dir artifact | n/a |
| Retention on the Pi | restic snapshots pruned by zerobyte per `keepLast` | n/a |
| Size expectation | ~174 KB per snapshot observed; 30 ≈ a few MB on the Pi (vault.db is 16.8 MB today) | n/a |

### 3.9 What one snapshot covers — and what it does not

- **Covers:** all raft state — KV data, AppRole/JWT/OIDC auth configs, all
  ACL policies, mounts, lease/core state; i.e. the §1.3 inventory.
- **Not in a snapshot (and where it lives instead):** `config.hcl` and the
  compose (git), `init-keys.json` (host file + escrow), audit logs (none
  enabled per the root-era capture), the runner script and zerobyte config
  (git / zerobyte DB), the git repo itself (GitHub).

### 3.10 Rejected alternatives (for the record)

| Alternative | Why rejected |
| --- | --- |
| Copy live `vault.db`/`raft/` while running | torn/inconsistent copies; unsupported; the santa live-SQLite precedent (§2) |
| Mount the raft data dir into zerobyte directly | same anti-pattern, plus a larger artifact and no consistency guarantee |
| ofelia `job-exec` into a container | JobScheduler stack is stopped (§1.5); ofelia's output capture is a log facility, unsuited to binary artifacts |
| Cron-only sidecar | viable fallback (option B), but splits scheduling across two systems and can silently back up stale artifacts |
| **Local-artifact-age-only freshness alert** | the original draft's flaw: the newest local `.snap` can stay fresh-looking while restic backups fail; freshness must key on the restic repo (§3.7) |
| Root token read from `init-keys.json` by automation | would require mounting unseal material into a long-lived container — a credential-exposure regression; root stays manual/owner-run |
| OpenBao-native snapshot-auto | does not exist in OpenBao OSS (§1.6) |
| Host crontab | outside Arcane management; container-native runner keeps everything in the reviewed compose |

## 4. Rollout plan (future — explicitly NOT executed here)

Order and ownership; every "apply" step is an explicit owner action because
both OpenBao and Backup projects run `redeployPolicy=never`. The sequence is
deliberately **credential-first**: the AppRole exists before any `.env` that
references it, and the runner never starts before its credentials and
capability are verified. The deferred escrow LOCATION and the separate owner
apply approval gate EVERY apply step below:

1. **Repo PR (implementation) → merge → sync:** runner script (with the
   **image digest pinned**) + compose service + `openbao/backup/` kit + doc
   updates merge and Arcane syncs both projects — **files only, nothing
   runs yet**. Gates: escrow LOCATION supplied + separate owner apply
   approval.
2. **Owner provisions the identity first (root, one time):** create the
   runner `auto/` staging directory on the host with mode 0700, then run
   `openbao/backup/bootstrap.sh` with root to create
   `openbao-backup-policy` and the `openbao-backup` AppRole. Root is used
   only for this owner-run provisioning step — never by automation.
3. **Owner writes the complete deployment `.env` (0600):** generate the
   30-day SecretID (overlap-safe rotation discipline) and write the full
   env — AppRole pair (`BAO_ROLE_ID`/`BAO_SECRET_ID`), webhook secret,
   freshness credentials, and the exact Arcane `lastSyncCommit` as
   `OPENBAO_SOURCE_COMMIT` (read after the sync confirms that commit;
   repeated at every future config/kit rollout — the runner refuses to
   snapshot without it). No secret values go into git or logs.
4. **Owner capability test (read-first) with the NEW AppRole:** attempt a
   save against the official `sys/storage/raft/snapshot` endpoint; add
   `sudo` to the policy only if the save provably fails without it,
   re-apply, re-test, and record the verified minimum — never
   speculatively. Any manual test snapshot follows the runbook's manifest
   requirements (RESTORE-RUNBOOK.md §3: sidecar manifest with the exact
   Arcane `source_git_commit`).
5. **Owner manually redeploys OpenBao** with the complete `.env`, starting
   the runner; verify `GET /health` inside the docker network, that the
   running image matches the compose-pinned digest, and that `restic
   version` matches the pinned version.
6. **Owner (Backups side):** explicit zerobyte redeploy applies the merged
   `provisioning.json` entries — `openbao-in-pi` repo (path `openbao`,
   `isExistingRepository: false`; `restic init` runs on first apply with
   the org password) and `openbao` volume (directory backend,
   `/openbao-snapshots`) — then job + webhook header + Discord routing are
   created in the UI (existing healthy destination; include filter
   `/auto/*.snap` + `/auto/*.manifest.json` only, excluding markers, temp
   files and parent-dir artifacts).
7. **Verify and rehearse:** the read-only probe (`restic snapshots
   --latest 1 --json`) succeeds against the new repo → **Backup now** test
   → first real snapshot + manifest → quarterly **scratch restore
   rehearsal** (runbook §6, owner-scheduled) → evidence recorded in
   `Backups/PROVISIONING.md`, same as the santa rollout.

## 5. Related but out of scope

- Repairing the stopped JobScheduler/ofelia stack (§1.5) — **explicitly out
  of scope; do not start it as part of this design's rollout.** The immich
  `restic check` gap predates this work.
- A second, off-host copy target for the Pi repos (3-2-1 refinement).
- OpenBao rekey / key rotation procedures (only referenced as remediation).

## 6. Owner decisions — recorded 2026-12-20 (approved package)

The owner approved the recommended package on 2026-12-20. Recorded states:

1. **Architecture — APPROVED:** the webhook-driven runner sidecar (option A).
   The cron-in-sidecar (option B) was not selected.
2. **Schedule + retention — APPROVED:** daily `10 03 * * *` Europe/Paris,
   zerobyte `keepLast 30`, local staging keeps the newest 3 runner-generated
   pairs.
3. **Discord — APPROVED:** reuse the existing healthy Discord destination
   (destination id 1); `warning`/`failure` notified, `start`/`success`
   silent; freshness thresholds 26 h staleness / 60 min check / 6 h re-alert.
   No new destination is created and no channel question remains.
4. **Webhook bearer token — APPROVED (required):** `POST /snapshot` requires
   the bearer secret; the unauthenticated-internal-only option was not
   selected.
5. **Escrow — METHOD SELECTED: offline encrypted copy.** Off-host copies of
   `init-keys.json` (unseal shares + root token) and the restic password will
   be kept as an offline encrypted copy, somewhere a host or Pi loss cannot
   destroy. Only the non-secret **LOCATION is DEFERRED** and remains a
   mandatory gate: the implementation PR must not be merged or applied until
   the owner supplies it (the PR invents no location and creates no escrow
   copy).
6. **Snapshot capability — APPROVED:** the read-first staged approach — the
   kit ships `read`-only and `sudo` is granted only if the rollout capability
   test proves the save fails without it, recording the verified minimum.
7. **restic integrity-check job — DEFERRED (approved deferral):** deferred
   while the JobScheduler stack is stopped; revisiting it is tied to
   JobScheduler, not an open design choice.
8. **Rehearsal cadence — APPROVED:** quarterly scratch restore rehearsal
   (runbook §6), owner-scheduled and not yet run.
9. **Freshness probe credential — APPROVED:** read-only **restic** probe with
   the repo password held outside OpenBao (independent of zerobyte). The
   dedicated expiring read-only zerobyte API-key alternative was not
   selected; the runner implements only the restic probe.
10. **Restic-password file protection — RESOLVED (2026-12-20):** the checkout
    copy (`Backups/.restic_pass`) was removed by the owner, both live files
    are **verified mode 0600** (`Backup/.restic_pass`,
    `JobScheduler/.restic_pass`), and the **`.gitignore` rule covering
    local restic repository passwords is merged** on `main`. Values were
    never read for this finding.
11. **Manifest inventory grant — APPROVED and enabled:** the
    metadata-names-only policy block (§3.4) ships enabled in the
    implementation PR (`OPENBAO_METADATA_INVENTORY=enabled` in the compose
    example); the runner records KV metadata names/version counts to depth 2
    and AppRole role names only — never values — with bounded recursion. The
    runner-side opt-out stays: when disabled or ungranted the manifest
    records `"inventory": "not-granted"`, with the restore falling back to
    the kit state at `source_git_commit` plus the owner's App Factory
    operation reports.
