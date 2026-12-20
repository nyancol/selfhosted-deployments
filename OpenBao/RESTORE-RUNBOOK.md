# OpenBao restore runbook

Companion to [`BACKUP-DESIGN.md`](BACKUP-DESIGN.md) (design, verified current
state, rollout plan). **This runbook is documentation only** — nothing here has
been executed against the live server. Restore work is owner-run; automation
never restores.

**Implementation status (2026-12-20):** the snapshot-runner implementation PR
exists but is **unmerged and unapplied** (see BACKUP-DESIGN.md §0). The restore
procedures below are unchanged and remain owner-run with root. Standing gates
and rules that the implementation does not change:

- **Escrow method selected; LOCATION deferred and mandatory.** The owner
  selected the offline-encrypted-copy method for off-host copies of
  `init-keys.json` (unseal shares + root token) and the restic password; only
  the non-secret LOCATION is deferred and mandatory: no merge/apply of the
  implementation PR until the owner supplies it, and no restore can succeed
  without the original shares — escrow is what makes a host loss survivable.
- **`OPENBAO_SOURCE_COMMIT` at every snapshot.** The owner sets it to the
  exact Arcane `lastSyncCommit` after a sync confirms that commit and before
  EVERY config/kit redeploy (§3 below); the runner fails closed when it is
  unset. On the restore side the rule is the mirror image: config/compose and
  kit expectations come from the manifest's exact `source_git_commit` —
  **never local git HEAD, never today's main** (§2, §3).
- **Quarterly scratch rehearsal (§6):** approved — owner-scheduled, not run
  yet. The runbook's procedures are rehearsed only in a scratch target.
- **Read-first capability test:** the backup AppRole ships read-only; `sudo`
  on the snapshot path is granted only if a future owner-approved capability
  test proves it required (BACKUP-DESIGN.md §3.4). No restore capability is
  ever granted to automation; root stays owner-run.
- **Restic integrity-check job for the new `openbao-in-pi` repo:** deferred
  while JobScheduler is stopped (BACKUP-DESIGN.md §1.5/§5).
- **Official raft snapshot only, never a live raft data-dir copy** (§5.3
  cold-copy path is the documented last resort, taken while stopped);
  the webhook is internal-only; the preserved pre-cutover artifacts
  (`openbao-pre-arcane-20261219T121520Z.snap`, `compose-pre-arcane.yaml`) are
  never touched by the runner's prune or the zerobyte include filter; and
  every restore runs the §4a credential-reconciliation pass. Alerting gaps
  are accepted as designed (BACKUP-DESIGN.md §3.7): a simultaneous runner +
  zerobyte failure silences both paths.

## 0. Safety rules (read first)

- **Never print, log, or commit secret material.** Root token and unseal keys
  are read into shell variables per run and never echoed. This applies
  doubly inside incident channels and PRs.
- **Verification and reconciliation use public endpoints or the
  super-operator AppRole only.** Endpoints that return 403 to the AppRole
  (`sys/policies/acl`, `auth/github/role`, …) are left untouched, not
  bypassed. The root token is reserved for the **owner-run restore path
  itself** (and the one-time provisioning steps the owner approves) — never
  for read-only inventory gap-filling.
- **Never re-initialize an existing data directory.** `sys/init` on a
  populated raft dir destroys state. Re-initialization is only valid on a
  confirmed-empty directory (Procedure A) or a scratch rehearsal target
  (§6).
- **Never restore into the live raft directory while the server runs** except
  through the supported API restore (Procedure B), and never hand-copy files
  into `/openbao/data` while `openbao` runs.
- Restores must hit the **active node directly**: run with
  `BAO_MAX_RETRIES=0 BAO_DISABLE_REDIRECTS=true` (single-node cluster: that
  is the only node).
- `snapshot-force` bypasses the seal-key consistency checks — use it only
  where this runbook says so (fresh/rehearsal targets), and only after
  confirming the original unseal material is at hand.
- The restore is done when verification (§4) **and** credential
  reconciliation (§4a) pass — a successful restore request alone is not
  success ("Success means the request was accepted, not that recovery is
  complete").

## 1. Health-code semantics used throughout

`GET /v1/sys/health` (the compose healthcheck accepts any of these — that is
about server *reachability*, not serviceability):

| Code | Meaning | Expected when |
| --- | --- | --- |
| `501` | initialized: false | fresh, uninitialized target (Procedure A step 2) |
| `503` | sealed | initialized but not yet unsealed (mid-unseal) |
| `429` | unsealed but **standby** | unexpected on this single-node cluster — investigate, never ignore (live value on 2026-12-20: `standby=false`) |
| `200` | unsealed **active** | normal; required at every "verify" step below |

`GET /v1/sys/seal-status` additionally reports `t=3`, `n=5`, `version`,
`storage_type=raft` — verified live on 2026-12-20 (and independently
re-verified by the coordinator); see §2 for what these numbers are: a
*reference capture*, not the restore comparison target.

## 2. Baselines are snapshot-time, not fixed

**A restore is verified against the state as it existed at the snapshot being
restored — never against a fixed calendar baseline and never with an
"or newer is fine" rule.** The mapping from a snapshot file to its exact
repo era is the **`source_git_commit` recorded in the snapshot's manifest**
(BACKUP-DESIGN.md §3.3a — set by the owner from the Arcane `lastSyncCommit`
at every rollout). Three real sources, no versioned change-log file
involved:

1. **The repo kits at `source_git_commit`.** Policies, AppRole role
   definitions and JWT roles are versioned;
   `git show <source_git_commit>` (or a checkout of that commit) gives the
   exact expected policy/role content for the snapshot's era.
2. **The owner's App Factory operation reports.** App onboardings, KV
   provisioning, SecretID rotations and re-imports are reported operations
   (the bao-operator skill requires a report each time; the reports live in
   the operator/owner record, not as a repo file). The operations reported
   between the snapshot timestamp and the restore are exactly what the
   restore rolls back — each one needs a reconciliation decision in §4a.
3. **A live capture before overwriting.** When the broken server is still
   readable, take an AppRole-permitted inventory (KV metadata tree, AppRole
   role list) **before** the restore. This is the **current pre-restore
   state — used to identify changes**, not direct evidence of the snapshot
   era: diffing it against the post-restore state shows what the restore
   rolled back, and any difference between it and the snapshot's manifest
   inventory marks exactly where the recorded sources and reality disagree.

### 2a. Reference capture (2026-12-20) — provenance-labeled

This is an example of the inventory format and a known-good reference. It is
**not** the comparison target for future restores.

- **Public endpoints (verified, re-verified by the coordinator):** health
  `200` (`initialized=true`, `sealed=false`, `standby=false`); seal-status
  `type=shamir`, `t=3`, `n=5`, `version=2.7.4`, `storage_type=raft`.
- **AppRole-permitted (verified via the super-operator AppRole):**
  - **AppRole roles — exactly:** `brick-dev`, `brick-prod`, `orca-bot`,
    `places-dev`, `places-prod`, `santa-dev`, `santa-prod`,
    `super-operator`. The former `arcane-operator`, `bao-operator` and
    `pocketid-operator` AppRoles were **revoked on 2026-12-19** and must
    **not** be expected after a restore; if a restored snapshot predates the
    revocation, those roles come back in the restored state and must be
    **removed again** during reconciliation (§4a), not treated as healthy
    state.
  - **KV tree (metadata, 2 levels):** `arcane`;
    `brick/{dev,preprod,prod}`: `app`, `pocketid/`;
    `places/{dev,preprod,prod}`: `app`, `pocketid/`, `github-app` (dev: no
    `github-app`), `google`;
    `santa/{dev,preprod,prod}`: `app`, `pocketid/`, `github-app`, `backup`
    (preprod+prod), `resend` (preprod+prod);
    `tooling/`: `pocketid-admin`, `stitch`, `zerobyte-admin`.
- **Captured with root on 2026-12-20 (BACKUP-DESIGN.md §1.2a); NOT
  re-verified via the AppRole — treat as unverified:** auth methods
  (`approle`, `github` (jwt), `oidc`, `token`), ACL policy name list, audit
  device list (none), raft peer list (single node, leader). For restore
  comparison, derive the policy/role expectations from the kit state at the
  manifest's `source_git_commit` instead (§2); do not use root to re-verify
  these outside the owner-run restore itself.

## 3. The restore set (what must exist before any procedure)

| Piece | Source | Notes |
| --- | --- | --- |
| Snapshot file `*.snap` | restic repo `openbao-in-pi` on the Pi (`http://192.168.1.121:8000`, path `openbao`), restored via zerobyte (UI "restore to path") or `restic restore` with `RESTIC_REPOSITORY_BASE` + `RESTIC_PASSWORD_FILE` | verify size + `sha256sum` against the manifest and zerobyte's run record before trusting it |
| **Sidecar manifest `*.manifest.json` (required)** | same restic snapshot as the `.snap` (restored together — the zerobyte job includes both file kinds) | **required, not optional:** it carries the snapshot's `source_git_commit` (the exact Arcane-confirmed repo commit), timestamp, sha256 and the metadata-names inventory; without it the snapshot's era is not established and §2's comparison cannot run. Contains no secret values |
| `config.hcl` + `compose.yaml` | **git at the manifest's exact `source_git_commit` — no substitution.** If that commit or the manifest is unavailable, **stop and get owner resolution**; never substitute today's `main` or a local git HEAD, which would restore the wrong era | a snapshot contains **only raft storage** |
| `init-keys.json` | host file (0600) **or** the owner's escrow copy | holds the 5 Shamir shares + root token; the snapshot cannot be opened without the *original* shares |
| Restic password | `RESTIC_PASSWORD_FILE` in the deployment env, or escrow | never stored in OpenBao (by design); see BACKUP-DESIGN.md §3.6 for the file-hygiene findings |
| App kits / policies | git at the manifest's `source_git_commit` | used for the snapshot-era comparison (§2 source 1), and re-applied only if verification shows drift |
| App Factory operation reports | the owner's/operator's reports for operations between the snapshot timestamp and the restore | drives the §4a reconciliation list (source 2 in §2) |

Manual one-off snapshot (owner-run, e.g. before risky changes; the same
endpoint the runner automates — including the sidecar manifest, so the
snapshot stays mappable to its era). **The exact Arcane `lastSyncCommit`
is a required input** — read it from the Arcane OpenBao sync (read-only
project/sync read) and use it verbatim; do **not** substitute local git
HEAD, which can differ from the synced deployment. This is the same value
the owner sets as `OPENBAO_SOURCE_COMMIT` in the deployment `.env` at
every rollout (BACKUP-DESIGN.md §3.3a) — one duty, two consumers:

```bash
AUTO=/home/yann/Documents/selfhosted-deployments-state/OpenBao/backups/auto
# REQUIRED: the exact Arcane lastSyncCommit of the OpenBao sync, confirmed
# by a sync BEFORE this snapshot. Read it read-only from Arcane; abort if
# it cannot be established — do not guess and do not use local git HEAD.
SRC_COMMIT=$(curl -fsS -H "X-API-Key: $ARCANE_API_KEY" \
  "$ARCANE_HOST/api/agents/0/gitops/syncs/<openbao-sync-id>" \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["data"]["lastSyncCommit"])')
# openbao-sync-id: find the sync named "OpenBao" in the sync list (re-list
# by name; do not trust a remembered id). $ARCANE_API_KEY/$ARCANE_HOST come
# from the standard transient AppRole fetch — never printed, never stored.
[ -n "$SRC_COMMIT" ] || { echo "refusing: no source commit — snapshot would be unmappable" >&2; exit 1; }
ROOT=$(python3 -c 'import json;print(json.load(open(
  "/home/yann/Documents/selfhosted-deployments-git/OpenBao/openbao/init-keys.json"))["root_token"])')
TS=$(date -u +%Y%m%dT%H%M%SZ)
curl -fsS -H "X-Vault-Token: $ROOT" http://127.0.0.1:8200/v1/sys/storage/raft/snapshot \
  > "$AUTO/openbao-$TS.snap" && chmod 600 "$AUTO/openbao-$TS.snap"
SHA=$(sha256sum "$AUTO/openbao-$TS.snap" | cut -d' ' -f1)
SIZE=$(stat -c %s "$AUTO/openbao-$TS.snap")
printf '{"timestamp_utc":"%s","file":"openbao-%s.snap","sha256":"%s","size":%s,"source_git_commit":"%s","inventory":"owner-captured separately"}\n' \
  "$TS" "$TS" "$SHA" "$SIZE" "$SRC_COMMIT" > "$AUTO/openbao-$TS.manifest.json"
chmod 600 "$AUTO/openbao-$TS.manifest.json"
unset ROOT   # token lived only in this shell
```

(After rollout this writes into the `auto/` staging area, alongside the
manifest; the preserved pre-cutover artifacts in the parent dir are never
touched.) The vault-content inventory part is owner-filled — the same
AppRole-permitted metadata capture used for baselines (§2).
`init-keys.json` currently holds the only copy of the unseal material on
the host; the design's escrow decision in BACKUP-DESIGN.md §6 exists so that
host loss does not destroy the ability to open snapshots.

## 4. Verification checklist (after ANY restore)

Run all of it; a single failed check means "not restored". Comparison
target: the snapshot-time baseline (§2), never a fixed date.

1. `GET /v1/sys/health` → **`200`** (unsealed **active**; `429` standby on
   this single node is a failure, `503`/`501` mean the unseal/init steps
   were skipped or failed).
2. `GET /v1/sys/seal-status` → `sealed=false`, and `t`/`n` equal to the
   snapshot-era seal configuration (`t=3`, `n=5` in the reference capture;
   a rekey after the snapshot would legitimately change these — the
   snapshot-era kit state and operation reports decide which is expected).
3. Raft single-node leadership (AppRole-permitted check where available;
   the peer list itself was a root-era capture — compare against the
   `source_git_commit` era rather than the fixed reference).
4. AppRole login with an operator pair (super-operator) → token issued;
   `token/lookup-self` shows the expected policy.
5. `LIST secret/metadata?list=true` → top-level keys match the snapshot-era
   baseline (`arcane`, `brick/`, `places/`, `santa/`, `tooling/` in the
   reference capture); spot-check two levels deep against the snapshot's
   **manifest inventory** (§3.3a of BACKUP-DESIGN.md; when it records
   `"inventory": "not-granted"`, fall back to source 1 + 2 of §2).
   Metadata only — values are never read here.
6. `LIST auth/approle/role` → matches the **snapshot-era** role list —
   the snapshot's manifest inventory (if decision 11 approved) and/or the
   kit state at the manifest's `source_git_commit` (reference capture, §2a:
   the eight roles listed there). Roles that were revoked
   *after* the snapshot (e.g. the three operator roles) may reappear —
   they are rollback artifacts to be removed again in §4a, not healthy
   state.
7. **JWT roles and ACL policies:** `auth/github/role` and
   `sys/policies/acl` return 403 to operator AppRoles — **leave them
   untouched**; compare expected content against the kit state at the
   manifest's `source_git_commit` and the operation reports (§2). Root may
   list them only as part of the
   owner-run restore itself.
8. Optional drift repair: re-run the platform/app bootstrap scripts
   (`openbao/bootstrap.sh`, `apps/<app>/bootstrap.sh`) — they are idempotent
   by design; re-apply only if a check above shows drift. This is
   owner-run provisioning work, not verification filler.
9. **Then run the credential reconciliation (§4a) — it is part of the
   restore, not an optional extra.**

## 4a. Post-restore credential reconciliation (required)

A restore rolls every credential-backing state back to the snapshot moment.
Anything rotated or changed *after* the snapshot is now stale, and the
restored state is the stale side. Reconcile before declaring recovery done:

- **AppRole SecretIDs.** Every consumer location from the bao-operator skill
  must be login-tested: `~/.orca/bots/*/.env` (orca-bot, super-operator),
  `~/.config/openbao/<app>-dev/{role_id,secret_id}` (santa, places, brick),
  and the Arcane prod envs (`~/Documents/selfhosted-deployments/<App>/.env`
  for santa, places, brick). A login failure means the snapshot predates a
  rotation: fix overlap-safe — generate a new SecretID, write it to the
  existing location (same format, 0600, atomic), **verify the login**, then
  destroy the old value. Never destroy before the replacement is verified.
- **KV values consumed by apps.** Restored KV rolls back to snapshot-era
  values; anything rotated afterwards (santa `backup` hook tokens, resend
  keys, google keys, `session_secret` values, github-app keys) can now
  disagree with what the app or the external service holds. For each app:
  boot/login smoke test against the restored values; where an app or a
  service rejects them, re-import the current value (`apps/<app>/import-secrets.sh`
  for env-file sources; the approved secret-staging flow for hook tokens).
  Values are never printed — verify by behavior and field inventory.
- **OIDC client secrets (pocketid clients).** The restored KV holds
  snapshot-era client secrets; if Pocket ID or an app rotated its client
  secret after the snapshot, the pairs mismatch. Reconcile by updating the
  restored KV entry from the live Pocket-ID client (or re-provisioning the
  client) so both sides agree, then smoke-test one OIDC login per affected
  app.
- **Revoked-era AppRole roles** (§2a): if the snapshot predates the
  2026-12-19 revocation, `arcane-operator`, `bao-operator` and
  `pocketid-operator` reappear in the restored state — destroy those roles
  (and any SecretIDs) again as part of reconciliation.
- **Bookkeeping:** every rotation/re-import performed here is reported per
  the App Factory runbook (source 2 in §2), so the *next* restore's
  reconciliation starts from a complete picture.
- **Root remains owner-run restore-only:** the re-provisioning and
  re-import steps above run under the owner's root when needed, exactly
  like the App Factory setup runbook — automation never does this.

## 5. Restore procedures

CLI notes for this host: `bao` may not be installed on the host — run CLI
commands inside the container
(`docker exec -e BAO_ADDR=http://127.0.0.1:8200 -e BAO_TOKEN="$TOKEN" openbao bao …`)
or use the equivalent curl calls; tokens stay in shell variables either way
and are never echoed.

### 5.1 Procedure A — bare-metal / lost data dir (fresh target)

Use when `/openbao/data` is lost, corrupt, or the host was rebuilt. The
snapshot's own keys rule the restored state afterwards.

1. **Stop and quarantine:** stop the `openbao` container; move the damaged
   dir aside (`mv …/selfhosted-deployments-state/OpenBao/data
   …/data.corrupt-<UTC>`); start the container again with an **empty** data
   dir (compose recreates it).
2. **Confirm uninitialized:** `GET /v1/sys/health` → `501`;
   `sys/seal-status` → `initialized=false`.
3. **Bootstrap a temporary cluster:** `bao operator init` (or
   `POST /v1/sys/init`) with `-key-shares=5 -key-threshold=3` to match the
   original shape. Capture the JSON to a **0600 temp file**, never to the
   terminal; extract the initial root token and shares into shell vars.
4. **Unseal the temporary cluster** with the *temporary* shares (3 of 5) so
   the restore API is reachable (health must be `200`).
5. **Restore (forced — independently initialized target):**

   ```bash
   BAO_MAX_RETRIES=0 BAO_DISABLE_REDIRECTS=true \
     bao operator raft snapshot restore -force /path/to/snapshot.snap
   ```

   Run once; on timeout inspect logs/state before deciding on a retry.
   `BAO_CLIENT_TIMEOUT` may need raising for large snapshots.
6. **Seal, then unseal with the ORIGINAL shares** from `init-keys.json`
   (`bao operator seal`; then `bao operator unseal` × 3 with three of the
   five original shares). A target-generated key cannot open the restored
   state — the temporary keys from step 3 are now irrelevant.
7. **Verify (§4) and reconcile (§4a).** Delete the step-3 temp file
   (`shred -u`).

After Procedure A the *original* `init-keys.json` remains the unseal/root
material (the temp cluster's keys are discarded).

### 5.2 Procedure B — in-place point-in-time restore (server healthy)

Use to roll the live (initialized, unsealed, healthy) cluster back to a
snapshot — e.g. bad writes, accidental mass deletion. Seal keys are
consistent by definition (same cluster), so **no `-force`**:

1. Take a **pre-restore safety snapshot** (§3) so the rollback itself is
   reversible.
2. `BAO_MAX_RETRIES=0 BAO_DISABLE_REDIRECTS=true bao operator raft
   snapshot restore /path/to/snapshot.snap` against `http://127.0.0.1:8200`
   with the root token in a shell var.
3. `bao operator seal` → unseal with the original shares (3 of 5, manual
   Shamir unseal).
4. **Verify (§4) and reconcile (§4a).**

Window note: tokens minted after the snapshot moment stop working; apps
re-login automatically (short TTLs by design), but every credential changed
after the snapshot still needs §4a. Do the restore in a quiet window anyway.

### 5.3 Emergency alternative — cold data-dir copy (no API, no snapshot)

Only if snapshot restore is impossible (e.g. no snapshot exists): stop the
server, restore the whole `/openbao/data` directory from a **cold** copy
(taken while the server was stopped), keep ownership/permissions
(`vault.db` is 0600 and the container uid owns it), start, unseal with the
original shares. Copies taken while the server ran are **not** trustworthy
(§2 of BACKUP-DESIGN.md). This path is last-resort; it preserves the
existing keys, so no `-force` dance applies — but §4a still applies.

## 6. Scratch restore rehearsal plan (approved quarterly; owner-scheduled, not yet run)

Goal: prove end-to-end restorability without touching prod — the same
discipline the santa backup proved on day one. Approved cadence: **quarterly
(owner-scheduled, not yet run)** and after any key rotation or OpenBao version change.

1. **Fetch a snapshot** from the Pi repo (restic/zerobyte restore to a temp
   dir) **together with its manifest**; verify the file's size + sha256
   against the manifest and the run record. The manifest's timestamp and
   inventory define the rehearsal's verification baseline — that snapshot's
   era (§2).
2. **Scratch target** — isolated, never named `openbao`, never on
   `openbao_default` (prod apps resolve `openbao` by docker DNS; a scratch
   container must not be reachable under that name and must never join or
   contact the prod cluster):

   ```bash
   docker network create openbao-rehearsal
   docker run -d --name openbao-rehearsal \
     --network openbao-rehearsal \
     -p 127.0.0.1:8299:8200 \
     -v /tmp/opencode/openbao-rehearsal-data:/openbao/data \
     -v /tmp/opencode/openbao-rehearsal-config:/openbao/config:ro \
     openbao/openbao:2.7.4 server
   ```

   with a scratch `config.hcl` (copy of the real one):
   `node_id = "openbao-rehearsal"`, listener on `8200` inside the container,
   `api_addr = "http://openbao-rehearsal:8200"`; host publication is
   loopback-only (`127.0.0.1:8299`) for operator access.
3. **Init + unseal the scratch** (`POST /v1/sys/init` → temp 0600 file →
   unseal with the scratch shares; health `501` → `503` → `200`).
4. **Restore:** `BAO_MAX_RETRIES=0 BAO_DISABLE_REDIRECTS=true bao operator
   raft snapshot restore -force snapshot.snap` (independently initialized
   target → `-force`, per the documented semantics).
5. **Seal + manual Shamir unseal with the ORIGINAL shares** (3 of 5 from
   `init-keys.json`) — this is the step that proves the escrowed key
   material actually opens the backup.
6. **Verify (§4)** — the full checklist against the snapshot-era baseline,
   including the AppRole login and the §2a-style inventories. A scratch
   rehearsal that only checks "server boots" proves nothing; the inventory
   comparisons are the test. (§4a reconciliation does not apply to the
   scratch — it is destroyed afterwards — but note in the evidence which
   credentials a *real* restore of this snapshot would need to reconcile.)
7. **Teardown:** stop/remove the scratch container, remove the temp data +
   config dirs and the scratch network, `shred -u` the temp init file. Keep
   the snapshot. Record evidence (commands, timestamps, health codes,
   inventory diffs — **no secret values, ever**) in this file or
   `Backups/PROVISIONING.md`, like the santa rehearsal record.
8. **Never** point any app at the scratch server; **never** copy
   `init-keys.json` into a synced tree or container mount during the
   rehearsal.

## 7. Failure notes

- Snapshot/restore can exceed the default client timeout on large stores →
  `BAO_CLIENT_TIMEOUT` (docs); our store is tiny (174 KB observed), so this
  is unlikely, but the knob is documented here for the future.
- `restore` does not follow redirects and must target the active node —
  with `BAO_DISABLE_REDIRECTS=true` a stray standby gets a loud error
  instead of a silent no-op.
- If the cluster is sealed mid-restore (reboot), finish the unseal with the
  ORIGINAL shares; never re-initialize to "fix" a sealed state.
