# LGTM shared-deployment migration — inventory & runbook

Item 43: move the LGTM observability stack out of Brick-Master-Tracker into
this repo as the canonical, Arcane-managed shared deployment. This phase is
inventory + desired state only; **no live sync, redeploy, or cutover has been
performed from here.** Owner confirmation gates each cutover step below.

> **Status update (2026-12-20):** declarative Brick dashboard provisioning
> (provider + JSON read-only mounts, stable uid `brick-red`) was added in
> PR #7 and removed at owner request — `Lgtm/dashboards-provider.yaml` and
> `Lgtm/dashboards/brick-red.json` no longer exist, and the compose mounts
> are gone, so nothing recreates the dashboard. The manual dashboard
> (uid `ad8wsk6`) was deleted separately with owner approval. Rollback:
> revert the removal PR and redeploy; Grafana re-provisions from Git at
> startup. Sections 1–5 below remain the dated 2026-12-19 snapshot.

## 1. Current state (as of 2026-12-19)

### Live stack (Docker, read-only inspection)

| Item | Value |
|---|---|
| Container | `lgtm`, image `grafana/otel-lgtm:0.32.1` (digest image built 2026-09-04), healthy |
| Compose project | `lgtm` (`com.docker.compose.project`) |
| Project dir | `/home/yann/Documents/selfhosted-deployments/lgtm` (= `/app/data/projects/lgtm` in Arcane) |
| Named volume | `lgtm_lgtm-data` → `/data` (the only mount; **no bind mounts**) |
| Networks | `telemetry` (created by this compose, pinned `name: telemetry`), `caddy_public` (external) |
| Ports | container `4318` (OTLP/HTTP) and `3000` (Grafana UI); published on the host as `4318` and `3001` — both on `0.0.0.0`. Container `3001` serves nothing (host `3001` maps to container `3000`) |
| Env | `GF_SECURITY_ADMIN_USER` / `GF_SECURITY_ADMIN_PASSWORD` interpolated from host-side `.env` in the project dir |
| Retention | No retention settings configured anywhere — image defaults; all Prometheus/Loki/Tempo/Grafana state lives under `/data` |
| Dashboard | `dashboards/brick-red.json` ("Brick Tracker — RED + Sessions/Actions", 8 panels) is synced to the project dir but **not mounted**; the dashboard was imported into the Grafana UI manually. Datasource = the image's auto-provisioned `prometheus`. No alert files exist. |

### Arcane wiring (v3.3.1, API read-only)

- GitOps sync **`lgtm`** (id `bbff6550-21c3-41df-8362-6088ea2bee3e`): repository
  "**Brick Tracker**" (`https://github.com/nyancol/Brick-Master-Tracker`), branch
  `main`, composePath **`obs/compose.yaml`**, syncDirectory — synced files
  `.env.example`, `compose.yaml`, `dashboards/brick-red.json`.
- Target project **`lgtm`** (id `d594e95c-9ea3-44d5-a4ab-4777a0cf86ca`), dirName
  `lgtm`, `gitOpsManagedBy` = the sync id, `lastSyncCommit bfc329f` (Brick main
  HEAD). autoSync every 5 min, mode `deploy`, `redeployAfterSync: false`,
  `backupOnSave: true`.
- Env-file convention: this repo tracks `.env.sample` (Arcane, Immich,
  ReverseProxy, VaultWarden), and live project dirs confirm Arcane syncs it
  through (Immich/ReverseProxy/VaultWarden/Places live dirs carry it next to
  their host-side `.env`). The Brick-source sync copied Brick's
  `.env.example` naming — the shared repo keeps `.env.sample`.
- The host-side `.env` in the project dir is **never synced** — the Grafana
  password stays host-only. After the re-point, the live dir's stale
  `.env.example` (Brick naming) may linger harmlessly; removing it is
  optional host hygiene, not part of this migration.
- This is the coupling being removed: the shared LGTM deployment currently
  sources from the Brick repo's `obs/` subfolder.

### Telemetry consumers (live containers on the `telemetry` network)

- `brick-tracker` (prod): `OTEL_EXPORTER_OTLP_ENDPOINT=http://lgtm:4318`,
  `OTEL_SERVICE_NAME=brick-tracker`,
  `OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=production`.
- `brick-tracker-preprod` (currently down; when run it exports the same
  endpoint with `deployment.environment.name=preprod`, host port 5173).
- `places` and `santa` (Secret Santa) — **the stack is shared beyond Brick**
  and they depend on the same project, network, and container name.
- Host-run dev instances export to `127.0.0.1:4318` (loopback per spec).

### Brick repo assets tied to LGTM (later removal phase)

- `obs/` — compose.yaml, .env.example, host-side obs/.env (secret, gitignored),
  dashboards/brick-red.json.
- Documentation references: `compose.yaml` telemetry comment (points to
  `obs/compose.yaml`), `compose.preprod.yaml` header, `mise.toml` preprod task
  note, `.agents/skills/ops-observe/SKILL.md` + `scripts/lgtm-query.sh`
  ("sources of truth" point at `obs/compose.yaml` / `obs/.env`), openspec
  telemetry specs (`openspec/specs/telemetry-backend/spec.md` is the live
  contract; `changes/archive/2026-09-05-add-otel-observability/` is historical).
- Runtime contract: `server/telemetry.ts` enables telemetry iff
  `OTEL_EXPORTER_OTLP_ENDPOINT` is set and `OTEL_SDK_DISABLED != true`; the
  prod compose default endpoint is `http://lgtm:4318`.

## 2. Volume / data preservation plan

- The migration is a **sync-source re-point of the existing Arcane project**,
  not a new deployment: sync name `lgtm`, project record `lgtm`
  (dirName `lgtm`), compose project `lgtm` all stay. The pinned `name: lgtm`
  in the shared compose freezes the project name even if the target dir were
  ever renamed, so `lgtm_lgtm-data` keeps attaching and telemetry history
  survives.
- **Nothing to copy**: the named volume is never touched; there are no bind
  mounts to migrate. Grafana UI state, imported dashboard, and all metric /
  log / trace history live in `lgtm_lgtm-data` and remain with the running
  container throughout.
- The Grafana admin password lives only in the host-side project-dir `.env`
  (never synced, never committed). It survives the re-point unchanged.
- Rollback path A: re-point the `lgtm` sync back to Brick repo
  `obs/compose.yaml` and re-sync (files are identical → zero-downtime).
- Rollback path B: Arcane's `backupOnSave: true` keeps per-sync backups of the
  project dir; plus the Brick repo `obs/` remains intact until explicit
  cleanup approval.
- Explicitly forbidden: `docker compose down` on the `lgtm` project (would
  remove the `telemetry` network that brick-tracker/places/santa reference as
  external) and any deletion of `lgtm_lgtm-data`.
- **Backup coverage (verified read-only, 2026-12-19): `lgtm_lgtm-data` is NOT
  backed up.** Evidence: (1) `Backups/provisioning.json` — identical to the
  live zerobyte export — lists volume backups for caddy, immich, vaultwarden,
  pocket-id, places only, with zero `lgtm` mentions; (2) the zerobyte compose
  mounts no `lgtm` volume, so it cannot read the data; (3) a grep of
  zerobyte's own state store found no `lgtm` reference. Telemetry history
  currently lives only in the Docker volume. Adding zerobyte coverage is an
  owner decision, deliberately not included here.

## 3. Brick-side follow-up (later phase, after cutover is verified)

1. **Telemetry endpoint changes: none required.** The container name `lgtm`
   and network `telemetry` are identical in the shared deployment, so
   `OTEL_EXPORTER_OTLP_ENDPOINT=http://lgtm:4318` keeps working for prod,
   preprod, and dev. Only documentation references change.
2. Documentation-only changes in the Brick repo:
   `compose.yaml` telemetry comment and `compose.preprod.yaml` header (point
   to `obs/compose.yaml`), `mise.toml` preprod task note, README architecture
   references, `.agents/skills/ops-observe/SKILL.md` (sources of truth → the
   shared repo's `Lgtm/`; host endpoint queries unchanged),
   `openspec/specs/telemetry-backend/spec.md` deployment path wording.
   Archived openspec changes stay as history.
3. **Removal**: delete `obs/` from the Brick repo in its own PR — only after
   step 4 below is verified. Note the Brick `brick-tracker` sync will simply
   stop syncing `obs/*` files; its composePath (`compose.yaml`) is unaffected.
   Host-side `obs/.env` remains on disk until explicit cleanup approval.
4. **Verification after Brick cleanup**: `brick-tracker` sync still succeeds
   (fewer files, no `obs/*`), prod container stays healthy and keeps exporting
   (Grafana dashboard fresh data within minutes), preprod instance (next time
   it runs) exports with `deployment.environment.name=preprod`.

## 4. Ordered cutover & rollback runbook

**Phase A — shared LGTM deploy & verification (owner, after PR merge):**

1. Merge the `Lgtm/` desired-state PR into `main`.
2. In Arcane, edit the `lgtm` sync (id `bbff6550…`): repository →
   `https://github.com/nyancol/selfhosted-deployments`, branch `main`,
   composePath → `Lgtm/compose.yaml`, syncDirectory unchanged. **Do not
   rename the sync, do not change the project binding, do not enable
   redeploy.**
3. Run the sync once. Verify: `lastSyncCommit` = the new selfhosted-deployments
   commit; synced files = `compose.yaml`, `.env.sample`,
   `dashboards/brick-red.json` (identical content → no compose change);
   `docker ps` shows `lgtm` still running, healthy, same config-hash
   (no restart).
4. Telemetry verification: Grafana UI reachable, dashboard fresh data;
   spot-check `http_server_request_count_total` for brick-tracker, places,
   santa over the last 5 minutes; `lgtm` container logs clean.

**Phase B — application repointing:** none needed at runtime — the endpoint,
container name, and network are unchanged by design. The "repointing" is the
sync source change in step 2.

**Phase C — fresh telemetry verification:** trigger a request against prod
brick-tracker (or wait for periodic metrics export) and confirm the new sample
lands in Prometheus/Grafana (Explore → trace/metric from the last minute).
Also confirm places/santa still export.

**Phase D — Brick embedded-stack removal last:** the Brick-side follow-up in
§3 (docs update + `obs/` removal PR). Nothing live changes in this phase.

**Rollback at any point before Phase D:** re-point the `lgtm` sync back to
Brick `obs/compose.yaml` and re-sync. Volume and container are never touched.
After Phase D, rollback is still possible via git history in this repo.

## 5. Flags requiring owner confirmation

- **0.0.0.0 port bindings**: live `4318` and `3001` publish on all host
  interfaces; the telemetry-backend spec says OTLP ingest must be
  loopback-only. Preserved as-is here (no live behavior change this phase);
  tightening to `127.0.0.1:4318` is a recommended follow-up that changes
  live behavior and needs a deliberate go-ahead.
  → Resolved (item 44, owner-approved): `Lgtm/compose.yaml` now publishes
  OTLP HTTP as `127.0.0.1:4318:4318`; the live binding tightens at the next
  Arcane sync/redeploy. Container consumers keep `http://lgtm:4318` on the
  `telemetry` network and host-run dev keeps `127.0.0.1:4318` — both
  unchanged. Grafana host port `3001` stays on 0.0.0.0 in this change:
  tightening it was outside the item-44 scope and remains an owner decision
  (the Caddy `:8091` route now targets `lgtm:3000` — see next flag).
- **Caddy `:8091` route was broken** (verified 2026-12-19): the live
  `ReverseProxy/Caddyfile` targeted `lgtm:3001`, but the lgtm container only
  serves Grafana on container port `3000` (probe: `:3000` → 200,
  `:3001` → unreachable; route through Caddy → 502). Grafana was therefore
  reachable via host port `3001` only. Fixed 2026-12-19 in the
  owner-approved ReverseProxy follow-up: the Caddyfile now targets
  `lgtm:3000` (host port `3001` direct access is unchanged).
- **Dashboard provisioning**: the dashboard is manually imported; the synced
  `dashboards/brick-red.json` is a reference only. Auto-provisioning it via a
  compose mount would change live behavior — optional later improvement.
  → Handled: added in PR #7, removed at owner request on 2026-12-20 (see the
  status update at the top of this file).
- **No zerobyte backup** of `lgtm-data` (evidence in §2) — decide whether to
  add coverage before relying on the volume for long-term telemetry history.
- The repo folder is named `Lgtm` (sibling convention); the re-pointed sync
  composePath must spell it `Lgtm/compose.yaml`. Never rename the sync name
  `lgtm` or the project/dirName.