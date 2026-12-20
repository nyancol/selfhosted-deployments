# Backups: provisioning CI/CD (zerobyte)

How `Backups/provisioning.json` travels from a merged commit on `main` to the
production zerobyte. For what the file itself may contain, see
[`PROVISIONING.md`](PROVISIONING.md).

## Pipelines

| Workflow | File | Trigger | Runs on | Secrets |
|---|---|---|---|---|
| Zerobyte provisioning validation | `.github/workflows/zerobyte-provisioning-validate.yml` | PRs to `main` and pushes touching `Backups/**`, `.github/ci/zerobyte/**` | `ubuntu-latest` | none |
| Zerobyte provisioning deploy | `.github/workflows/zerobyte-provisioning-deploy.yml` | push/merge to `main` touching `Backups/provisioning.json` only, plus manual `workflow_dispatch` | `self-hosted` (homelab) | none stored in GitHub |

Both workflows run the same validator
(`.github/ci/zerobyte/validate_provisioning.py`) before anything is applied.
It re-implements the upstream provisioning schema for the **version pinned in
`Backups/compose.yaml`** (currently v0.46.0): root shape, `version: 1`,
non-empty `id`/`organizationId`/`name`, backend discriminators
(entry `backend` must equal `config.backend`), backend-specific required
fields and enum/port constraints, duplicate `(organizationId, id)` pairs, and
secret-reference **syntax** (`env://NAME`, `file://name`) without ever
resolving or printing a value. It also fails when the compose pin moves to a
version the validator does not know, so rules can never silently drift from
the binary that will parse the file, and it rejects unknown keys (upstream
would silently drop them — e.g. a hand-written `schedules` key).

The validation job additionally runs the unit tests
(`.github/ci/zerobyte/test_provisioning.py`), which exercise the validator
against fixtures and the **deploy/verify script against a local mock Arcane
API** — the mocked tests never contact production.

## Deploy sequence (merge to `main` that changes `provisioning.json`)

1. **Validate** the checked-out merged tree (same validator as PRs).
2. **Supersede check**: if `main` has already moved past this commit
   (`git ls-remote`), the run exits — the queued run for the newer commit
   deploys. This keeps the invariant that a run only ever applies its own
   merged commit.
3. **Credentials**: the job proves its identity with a GitHub OIDC JWT
   (`id-token: write` + the `production` GitHub environment) exchanged at
   OpenBao `auth/github` (role `selfhosted-deployments-deploy`, reachable only
   from the homelab network). The token can read exactly one path,
   `secret/data/arcane`; it is revoked immediately after the key is fetched.
   The Arcane API key lives only in step-local environment variables and is
   never printed or committed.
4. **Sync**: `POST /api/agents/0/gitops/syncs/<syncId>?action=sync` on the
   `Backup` gitops sync, then poll its status until `lastSyncCommit` equals
   the merged SHA (the sync always pulls the branch head, i.e. this commit).
5. **Redeploy**: `POST /api/agents/0/projects/<projectId>/deploy?action=redeploy`
   with `{"forceRecreate": true, "pullPolicy": "missing"}` — recreates only
   this project's single service (zerobyte; the project **is** zerobyte) and
   avoids pulling an image that is already present. No other project or
   service is touched; this is the same sync-then-redeploy flow the owner
   runs manually today.
   Provisioning applies **only at container startup** — upstream zerobyte has
   no live reload — so the recreate is what makes the merged file take
   effect.
6. **Verify** (read-only Arcane endpoints + unauthenticated HTTP, fails
   visibly on any miss):
   - the zerobyte container id **changed** (proves the recreate happened —
     a changed provisioning file with no recreate means nothing was applied);
   - zerobyte status `running` in the Arcane project runtime;
   - zerobyte answers HTTP < 500 on `https://backup.patates.club`;
   - the fresh container's logs contain the upstream success line
     `Synchronized N provisioned repositor… and M provisioned volume(s)` and
     no `Provisioning sync failed: …` line;
   - project `lastSyncCommit` equals the merged SHA.

`deploy_provisioning.py --dry-run` performs only the read-only checks
(status, runtime, HTTP) if you ever need to inspect state without deploying.

## Concurrency and ordering

`concurrency: zerobyte-provisioning-deploy, cancel-in-progress: false` —
deploy runs are serialized; a second merge queues behind the first instead of
running in parallel, so two merges cannot apply out of order. GitHub keeps at
most the running run plus the newest queued run: if three merges stack up, the
middle one may be skipped as superseded, and the final applied state is always
the newest merged commit (earlier states are never skipped *into*).

## Failure handling

Any failed check fails the workflow run visibly (non-zero exit, `FAIL` line
in the log). Nothing is auto-rolled back. Typical failures:

- *sync commit never matches* — check Arcane → GitOps for the `Backup` sync
  (repo credentials, `lastSyncError`).
- *container not recreated* — the redeploy did not restart zerobyte; the
  provisioning file was NOT applied. Re-run the workflow or redeploy the
  `backup` project from the Arcane UI.
- *`Provisioning sync failed: …` in logs* — the file failed upstream
  validation at startup; fix the reported error and re-run. Note upstream
  skips the file but still starts (existing resources are unaffected).
- *HTTP check fails* — zerobyte or its public entrypoint is down.

If the workflow cannot run at all (see setup below), the manual fallback is
the owner's existing flow: Arcane → sync `Backup` → redeploy project
`backup`.

## Rollback

Revert the JSON change on `main` (normal PR + merge). The deploy workflow
applies the reverted file exactly like any other change: sync + recreate +
verify. Provisioning is idempotent per stable `id` — provisioned resources
are updated in place, so rolling back to the previous desired state is safe.
Never delete zerobyte rows or data to roll back (see PROVISIONING.md).

## One-time owner setup (required before the deploy workflow can run)

The deploy workflow is intentionally inert until the owner enables three
things; none of them were performed while building this pipeline:

1. **Self-hosted runner for this repo** — no runner is currently registered
   for `nyancol/selfhosted-deployments` (the homelab runners serve
   `1001-restaurants`, `secret-santa`, `Brick-Master-Tracker`). Add a runner
   service registered against `https://github.com/nyancol/selfhosted-deployments`
   with the default `self-hosted` label, joined to the `openbao_default`
   docker network (same shape as the existing runners in
   `GitHubRunner/compose.yml`, which is managed outside Arcane gitops).
2. **GitHub environment `production`** — repo Settings → Environments →
   create `production`. No secrets belong in it; it exists so the OIDC JWT
   carries the `environment=production` bound claim (optionally add required
   reviewers to gate deploys).
3. **OpenBao kit** — apply
   `OpenBao/openbao/apps/selfhosted-deployments-cicd/bootstrap.sh` with the
   platform root token (command in the script header). It creates:
   - policy `selfhosted-deployments-cicd-policy` (read on `secret/data/arcane`
     only), and
   - JWT role `selfhosted-deployments-deploy` on `auth/github` bound to
     `repository=nyancol/selfhosted-deployments`, `environment=production`,
     and this workflow's file path, with 15m/30m token TTLs — the same
     federation shape as the `*-preprod` roles.

   If you prefer not to hand CI the operator Arcane key, the alternative is to
   mint a dedicated, scope-limited Arcane API key in the Arcane UI (gitops +
   project deploy permissions only) and store it at
   `secret/data/selfhosted-deployments/prod/cicd`; then widen the kit policy
   to that path instead. The workflow code does not change — it reads whatever
   `secret/data/arcane` contains today.

After setup, trigger the first run with a no-op provisioning change or
`workflow_dispatch` on `main`.

## Safety properties

- No secret values are committed, logged, or echoed; the deploy script
  carries the key only in memory (header auth) and tests assert it never
  appears in output.
- Validation is purely syntactic: `env://`/`file://` references are checked,
  never resolved.
- The pipeline only ever syncs the `Backup` gitops sync and redeploys the
  `backup` project; backup jobs, schedules, retention, notifications and the
  9 UI-managed resources stay untouched (see PROVISIONING.md).
- The zerobyte image pin is not modified by this pipeline.
