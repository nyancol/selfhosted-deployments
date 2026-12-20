# Brick prod data: bind mount → external named volume (one-time migration runbook)

**Status: DOCUMENTED, NOT EXECUTED.** Every step below runs only with
explicit owner approval, in this order. This runbook records the decided
procedure; nothing has been run against prod. The restore runbook of record
stays the app's `.agents/skills/ops-data/SKILL.md` (nyancol/Brick-Master-Tracker).

## Why

Prod brick data (SQLite `brick.db` in WAL mode plus `uploads/`) is a **bind
mount** under the Arcane brick-tracker project directory
(`…/selfhosted-deployments/brick-tracker/brick-tracker-data` → `/app/data`).
A bind mount inside the Arcane project directory is fragile as a backup
source (a repo-side clean of the project directory would destroy prod data —
flagged in the brick manifest's backup gap) and is the only prod store
zerobyte cannot mount as a clean external volume. Owner decision (item 59):
move prod data to the **external named volume**
`brick-tracker_brick-tracker-data` (compose project `brick-tracker`, volume
`brick-tracker-data`), the same pattern as santa's
`secret-santa_secret-santa-data`, still mounted at `/app/data`.

## Preconditions (all owner gates — verify each before touching anything)

1. **redeployPolicy=never on the brick-tracker Arcane project first.** The
   project currently auto-redeploys (`redeployPolicy=always`,
   `redeploy_after_sync=true`, `pull_image_after_sync=true`, autoSync every
   5 minutes — manifest evidence 2026-12-20). If the new compose reaches the
   sync while that policy holds, Arcane auto-redeploys brick onto the new,
   empty volume with no migration — an unapproved prod cutover. The policy
   change to `never` (files-only) must be verified live before the compose
   change merges; the subsequent manual redeploy is a separate owner approval.
2. **Canonical compose home decided.** The brick-tracker sync currently
   deploys `compose.yaml` from nyancol/Brick-Master-Tracker@main; this repo
   records the changed compose as `brick-tracker/compose.yaml` (unapplied
   desired state). Where the edit ultimately merges — the app repo (its
   snapshot-endpoint PR is handled separately by the BrickTracker operator)
   or by repointing the sync here — is the owner's call.
3. **Migration itself approved.** This runbook executed only on explicit
   owner order; the operator prepares, never executes, without one.
4. The zerobyte side (mount, provisioning entries) may merge independently —
   it file-syncs but cannot apply while the Backup project's
   `redeployPolicy=never` holds — but **no brick backup job may run before
   this migration completes** and the app-consistent snapshot path is
   verified end-to-end (see Backups/PROVISIONING.md, Brick section).

## Migration steps (cold window — brief prod downtime, like the ops-data cold copy)

1. **Announce + snapshot-freeze:** no brick backup job exists yet (gate 4);
   confirm none was created in the meantime before proceeding.
2. **Stop brick** (cold = consistent, the ops-data precedent):
   `docker stop brick-tracker`. Brick prod goes offline for the window.
3. **Create the external volume** (compose never creates it — `external:
   true`):
   `docker volume create brick-tracker_brick-tracker-data`.
4. **Copy the FULL bind-dir contents** — `brick.db`, its WAL/SHM sidecars
   (`brick.db-wal`, `brick.db-shm`) even if zero-length, and the whole
   `uploads/` tree, preserving ownership and permissions (files are
   root-owned in prod):
   `docker run --rm -v brick-tracker_brick-tracker-data:/mnt -v <arcane-project-dir>/brick-tracker-data:/src:ro alpine cp -a /src/. /mnt/`
   Then list both sides (`ls -laR`) and compare file counts and byte sizes —
   every file present, nothing extra.
5. **Integrity-check the copied database** through a read-only handle before
   anything boots against it (the app image ships better-sqlite3):
   `docker run --rm -v brick-tracker_brick-tracker-data:/app/data --entrypoint node brick-tracker:latest -e "const D=require('better-sqlite3');const db=D('/app/data/brick.db',{readonly:true});console.log(db.prepare('PRAGMA integrity_check').get());db.close()"`
   — want `{ integrity_check: 'ok' }`. A non-ok result stops the migration
   here; the old bind dir is still the source of truth.
6. **Switch the compose** to the external-volume line
   (`brick-tracker_brick-tracker-data:/app/data` — the recorded
   brick-tracker/compose.yaml) in the sync source the owner decided on, and
   let the files sync (or sync manually).
7. **Manual redeploy (owner-approved)** of the brick-tracker Arcane project —
   the recreate mounts the populated volume at `/app/data`. The app boots via
   the OpenBao entrypoint as usual; no secret handling is involved (no
   secret material lives in the SQLite data).
8. **Verify:**
   - `GET /api/healthz` → HTTP 200 `{"status":"ok"}` (public
     https://brique.patates.club/api/healthz);
   - data present: transfers list non-empty and consistent with pre-migration
     counts, an uploaded image renders (uploads/ came along);
   - `brick.db-wal` / `brick.db-shm` reappear in the volume as the app
     writes (fresh sidecars, normal WAL operation);
   - Arcane runtime shows the new service config (external volume source,
     not the bind path) and `lastSyncCommit` at the switched commit.
9. **Quarantine, do not delete, the old bind dir.** Leave
   `…/brick-tracker-data/` untouched through the soak window (it is the
   instant rollback source and holds the pre-migration ad-hoc copies).
   Removing or archiving it later is a separate owner decision after the
   first verified zerobyte snapshot + restore rehearsal on the volume.

## Rollback (any point before step 8 verifies)

`docker stop brick-tracker` → revert the compose to the bind-mount line →
owner-approved manual redeploy → `GET /api/healthz` 200 + spot-check data.
The bind dir was only ever read (`:ro` into the copy container), so prod
state is exactly as before the window. Afterwards, re-run nothing — the
migration can simply be re-attempted with owner approval.

## After the migration (separate gates, not this runbook)

Backups manual redeploy (mount `/brick-data` read-only + provisioning
entries) → zerobyte job creation (nightly 03:40 Europe/Paris, keepLast 10)
→ first snapshot → scratch restore rehearsal → Discord warning/failure
assignment. All recorded as pending owner gates in Backups/PROVISIONING.md.
