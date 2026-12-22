---
name: immich-telemetry
description: Analyze Immich's telemetry collected by the owner's LGTM observability stack — read-only queries against Prometheus, Loki and Tempo through Grafana's anonymously readable datasource proxy, with an inventory of what Immich does and does not emit, verified query recipes, and a digest routine. Load for any Immich telemetry, health check, usage digest, observability, or "how is Immich doing" task.
---

# Immich telemetry

Read-only analysis of Immich's telemetry in the LGTM stack (Immich v4.0.0). Query recipes verified 2026-12-22 against the live stack.

## The stack

- LGTM is **one container** (`grafana/otel-lgtm`, container name `lgtm`) bundling Prometheus (metrics), Loki (logs), Tempo (traces) and the Grafana UI. Deployed from `Lgtm/compose.yaml`, Arcane project `lgtm`, data volume `lgtm_lgtm-data`. A pyroscope datasource exists but is unused by Immich.
- One retention knob for all three stores: `LGTM_TELEMETRY_RETENTION` in `Lgtm/.env` (default `336h` = 2 weeks, see `Lgtm/.env.sample`).
- OTLP receivers: `http://lgtm:4318` inside the shared external `telemetry` docker network; a host loopback binding `127.0.0.1:4318` exists for host-run dev instances (never routed through Caddy).
- Access: Grafana UI on host port 3001 (`3001:3000`) and via Caddy `:8091`. From the host, the Grafana HTTP API at `http://127.0.0.1:3001` is anonymously readable — datasource-proxy queries need no credentials. This is a loopback/LAN-only convenience, not internet exposure (the Caddy site still requires Grafana login). Datasource uids: `prometheus`, `loki`, `tempo` (plus `pyroscope`).
- Immich side (`Immich/compose.yaml`): immich-server exposes Prometheus metrics on `:8081` (API server) and `:8082` (microservices); the LGTM Prometheus scrapes them every 30s as jobs `immich-api` and `immich-microservices` (`Lgtm/prometheus.yaml`). Series carry `otel_scope_name="nestjs-otel"`. Traces go via `OTEL_EXPORTER_OTLP_ENDPOINT=http://lgtm:4318` (`OTEL_SERVICE_NAME=immich-server`, `deployment.environment.name=production`). JSON logs (`IMMICH_LOG_FORMAT=json`) are tailed by the `immich-logs` sidecar (`grafana/alloy`, docker.sock discovery of containers whose compose service starts with `immich-`) and pushed to Loki → `service_name=immich_server` (underscore!).
- Other apps share the same stores — don't confuse tenants: Prometheus jobs/service_names `brick-tracker`, `places`, `secret-santa`; Loki `service_name`s `immich_server`, `brick-tracker`, `places`, `secret-santa`; Tempo `service.name` values `immich-server`, `brick-tracker`, `places`, `secret-santa`.

## What Immich emits (as of 2026-12-22)

### Prometheus (~370 series names prefixed `immich_`)

- Per-repository duration histograms `immich_<domain>_repository_<op>_duration_{bucket,sum,count}` — 118 ops (e.g. `immich_asset_repository_get_for_thumbnail_duration_count`, `immich_machine_learning_repository_check_duration_count`, `immich_job_repository_run_duration_count`). The op name is in the **metric name**, not a label; a shared repository can appear on both jobs.
- `immich_users_total`.
- Queue gauges `immich_queues_{background_task,backup_database,integrity_check}_{active,completed_total}`.
- Job success counters `immich_jobs_{database_backup,integrity_checksum_files,integrity_missing_files,integrity_missing_files_queue_all,integrity_untracked_files,integrity_untracked_files_queue_all,integrity_untracked_refresh,version_check}_success_total`.
- Families for websocket / crypto / session / storage / system_metadata / sync_checkpoint / plugin / map / partner / memory.
- **UNIT GOTCHA** (cross-checked live): the `immich_*_duration_*` histograms have **no unit suffix and are milliseconds** (ML check ~2.5 ms healthy; crypto sha256 hash ~0.37 ms; `job_repository_run` ~15 s average including queue wait). Generic runtime metrics DO use `_seconds` suffixes: `process_memory_usage`, `process_cpu_utilization`, `process_cpu_time_total`, `v8js_*`.
- **Absent for Immich** (known upstream gap, immich `instrumentation-http 0.301.2`): no `http_server_*` metrics (only brick-tracker exports those; places/secret-santa too) and no HTTP request spans. `nodejs_eventloop_*` metrics only exist for places/secret-santa, not Immich.

### Loki

- JSON lines `{level: log|warn|error, pid, timestamp (epoch ms), message, context}`; the Immich logger `context` (IntegrityService, VersionService, WebsocketRepository, DatabaseBackupService, ...) is a promoted label.
- Some lines are **not JSON** (multi-line output like `pg_dump exited (0)` / `pigz exited (0)`) — their level parses empty; match them with a line regex instead.
- Labels: `service_name`, `level`, `context`, `compose_service`, `container`, `deployment_environment_name` (plus `job`, `deployment_environment`, `service_instance_id`).

### Tempo

- `service.name=immich-server`. As of 2026-12-22 effectively **empty for Immich** — only the 4 setup-probe traces from the wiring work exist (`probe-span`, `manual-probe-span`, ...). DB/Redis/job spans do not arrive in practice (same upstream instrumentation gap). A legitimate search can return nothing — set expectations accordingly.

## Query recipes (curl from the host; verified 2026-12-22)

```bash
PROM=http://127.0.0.1:3001/api/datasources/proxy/uid/prometheus
LOKI=http://127.0.0.1:3001/api/datasources/proxy/uid/loki/loki/api/v1
TEMPO=http://127.0.0.1:3001/api/datasources/proxy/uid/tempo/api
```

### Prometheus

```bash
# health — both targets must be 1
curl -fsS --get --data-urlencode 'query=up{job=~".*immich.*"}' "$PROM/api/v1/query"
curl -fsS --get --data-urlencode 'query=immich_users_total' "$PROM/api/v1/query"

# 24h queue activity — per exact metric name (see GOTCHA below)
curl -fsS --get --data-urlencode \
  'query=increase(immich_queues_background_task_completed_total[24h])' "$PROM/api/v1/query"

# rarely-touched counters vanish from instant queries once stale
curl -fsS --get --data-urlencode \
  'query=last_over_time(immich_jobs_database_backup_success_total[24h])' "$PROM/api/v1/query"

# resources
curl -fsS --get --data-urlencode \
  'query=max_over_time(process_memory_usage{job="immich-api"}[24h])' "$PROM/api/v1/query"

# find hot ops first (topk keeps metric names, so a regex selector works here)...
curl -fsS --get --data-urlencode \
  'query=topk(10,{__name__=~"immich_.*_duration_count"})' "$PROM/api/v1/query"
# ...then per-op volume + average (avg ms = sum increase / count increase; values are ms)
curl -fsS --get --data-urlencode \
  'query=increase(immich_job_repository_run_duration_count[24h])' "$PROM/api/v1/query"
curl -fsS --get --data-urlencode \
  'query=increase(immich_job_repository_run_duration_sum[24h])' "$PROM/api/v1/query"
```

**GOTCHA (verified):** `rate()`, `increase()`, `max_over_time()`, `count_over_time()` and friends **drop the metric name**, so a bare regex selector like `{__name__=~"immich_.*_duration_count"}` collapses to one labelset per job and fails with `vector cannot contain metrics with the same labelset` (Immich encodes op/queue names in metric names, not labels — 158 series over just 2 labelsets). Functions that keep the name — `count()`, `topk()`, `last_over_time()` — work fine over the same selector. Workaround: query per exact metric name and aggregate client-side. Also: the API returns `status: "success"` (not `"ok"`).

### Loki

**GOTCHA (verified):** `/query_range` `start`/`end` are **nanoseconds** (epoch seconds + `000000000`); passing milliseconds returns 200 with **zero results** silently.

```bash
NOW=$(date +%s); START=$((NOW-86400))000000000; END=${NOW}000000000

# level counts over 24h (the empty-level bucket = non-JSON lines)
curl -fsS --get --data-urlencode \
  'query=sum by (level) (count_over_time({service_name="immich_server"}[24h]))' \
  --data-urlencode "start=$START" --data-urlencode "end=$END" --data-urlencode "step=86400" \
  "$LOKI/query_range"

# warn messages grouped (2026-12-22: 22x "File failed checksum", 1x plugin import, 1x path-to-regexp)
curl -fsS --get --data-urlencode \
  'query=sum by (message) (count_over_time({service_name="immich_server"} | json | level="warn" [24h]))' \
  --data-urlencode "start=$START" --data-urlencode "end=$END" --data-urlencode "step=86400" \
  "$LOKI/query_range"

# error check — empty result means no errors
curl -fsS --get --data-urlencode \
  'query=sum(count_over_time({service_name="immich_server"} | json | level="error" [24h]))' \
  --data-urlencode "start=$START" --data-urlencode "end=$END" --data-urlencode "step=86400" \
  "$LOKI/query_range"

# recent lines (newest first); values are [ts, "line"] pairs under stream
curl -fsS --get --data-urlencode 'query={service_name="immich_server"}' \
  --data-urlencode "start=$START" --data-urlencode "end=$END" \
  --data-urlencode "direction=backward" --data-urlencode "limit=20" "$LOKI/query_range"

# non-JSON backup lines
curl -fsS --get --data-urlencode 'query={service_name="immich_server"} |~ "pg_dump|pigz"' \
  --data-urlencode "start=$START" --data-urlencode "end=$END" "$LOKI/query_range"
```

**GOTCHA (verified):** Loki regex matchers are fully anchored — `message=~"checksum"` matches nothing; use `.*checksum.*`. Useful endpoint: `$LOKI/label/context/values?start=...&end=...` lists the live logger contexts.

### Tempo

```bash
# search by service over a bounded window (epoch SECONDS here, unlike Loki)
curl -fsS --get \
  --data-urlencode "tags=service.name=immich-server" \
  --data-urlencode "start=$((NOW-604800))" --data-urlencode "end=$NOW" \
  --data-urlencode "limit=100" "$TEMPO/search"
# result: traces[] with rootServiceName/rootTraceName

# tag values (NOT exhaustive — only reflects recently inspected blocks; a
# service with existing traces can be missing from it. Run a bounded search instead.)
curl -fsS "$TEMPO/search/tag/service.name/values"
```

**GOTCHAs (verified):** the `tags` param accepts **one** `tag=value` pair (repeating `service.name` errors `invalid tags: unexpected '=' at pos N`); while compaction runs, search metrics show tiny `inspectedTraces`/partial blocks — retry once before concluding "no traces". In Grafana Explore, Tempo needs an explicit time range to show older traces.

## Running a digest

Modeled on the first digest (2026-12-22), all read-only:

1. **Health**: `up{job=~".*immich.*"}` — both targets `1`; `immich_users_total`.
2. **Usage volume**: pick hot ops via `topk` on cumulative `_duration_count`, then per-op 24h `increase` of `_duration_count` / `_duration_sum` (sum across jobs where a repo appears on both); report calls + avg ms.
3. **Background activity**: per-name `increase` on the queue gauges' `*_completed_total`; `last_over_time` on `immich_jobs_*_success_total`; `immich_job_repository_run_duration_{count,sum}` increase for job count/avg.
4. **Resources**: `max_over_time` of `process_memory_usage`, `process_cpu_utilization`, `v8js_memory_heap_used_bytes` per job over 24h.
5. **Logs**: level counts (`log` 932 / `warn` 24 / empty 47 on 2026-12-22), warn messages grouped, error check (empty = clean).
6. **Backup evidence**: `last_over_time(immich_jobs_database_backup_success_total[24h])` plus Loki `|~ "pg_dump|pigz"` lines (`pg_dump exited (0)` / `pigz exited (0)`).
7. **Traces**: Tempo search — expect ~none for Immich.

Known recurring observations to re-check on later digests:

- v4 IntegrityService `File failed checksum` warnings — first pass on 2026-12-22 04:02 flagged 22 files (**unresolved follow-up**).
- ML check latency inflates during post-restart catch-up, then settles to ~ms.
- Upstream releases show up in logs (`Found v4.0.1, released at ...` while running v4.0.0) — worth noting in a digest when the running version differs.

## Scope & rules

- This skill is **read-only analysis**: query Prometheus/Loki/Tempo through the Grafana proxy; never hammer Immich's `:8081`/`:8082` directly (they are scrape-only endpoints). No credentials are needed for anything here.
- Changes to `Lgtm/` or `Immich/` telemetry config are NOT done through this skill — they follow the normal repo flow (PR → Arcane gitops sync → project redeploy; see the `arcane` skill).
