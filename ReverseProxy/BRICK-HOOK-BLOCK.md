# Brick hook path: public 404 block (proposed — not merged, not live)

Status: **PR only — nothing is merged, reloaded or live.** No Caddy
reload/restart, no Arcane sync/redeploy, no live service touched. The
running Caddy keeps passing every path until an owner-approved
forceRecreate redeploy happens after this merges.

## What

Exact-path public 404 blocks for `/api/v1/backup/snapshot` on **both public
Brick sites** in the `Caddyfile`, textually before the catch-all
`reverse_proxy` (santa PR #12 pattern, identical matcher + respond):

- `:8090` → `brick-tracker:5000` — brick **prod**. Public hostname
  `brique.patates.club` (brick manifest: prod origin, callback URL, Pocket-ID
  prod client callbacks; the site comment "BRICK TRACKER DEVELOPMENT" is a
  stale label). Manifest-verified route and prod health endpoint.
- `:8089` → `brick-tracker-preprod:5173` — brick **staging/preprod**. Public
  hostname `brique-dev.patates.club` (brick manifest: preprod origin and
  Pocket-ID [Test] client callback; the site comment "BRICK-STAGING TRACKER
  DEVELOPMENT" is a stale label).

Before this change both sites were **catch-alls** with no path filters.
After it, every other path still proxies (`reverse_proxy` stays
matcher-less); only the exact hook path is blocked.

## Why the block exists

Brick's backup snapshot endpoint is **internal-only by contract**: the
approved caller is direct zerobyte → `brick-tracker:5000` container traffic
on `caddy_public`, which bypasses Caddy entirely; the public fallback is not
approved. But the public sites proxy **every** path through, so once the app
endpoint lands and activates (Brick-Master-Tracker PR — handled separately by
the BrickTracker operator), the hook path would be publicly reachable through
`:8090` and `:8089`, gated only by the app's own bearer auth — exactly the
Secret Santa exposure that ended in santa PR #12's block. The owner chose to
block first this time.

## Ordering requirement: the block must be live before the endpoint activates

1. This PR merges (files only — the Caddyfile is a bind mount; a merge
   changes nothing that runs).
2. **Owner-approved ReverseProxy redeploy.** Note the santa precedent
   (rollout evidence in Backups/PROVISIONING.md): a **default redeploy did
   NOT recreate Caddy** (bind-mounted config, compose config unchanged) —
   the santa block went live only through a **forceRecreate** redeploy. The
   same applies here; "merged" is not "live".
3. Only after the block is verified live (public 404 with zero bytes on both
   sites, other paths still 200/proxying) may the Brick-Master-Tracker
   endpoint PR activate the hook path (merge/deploy/enable).
4. The zerobyte-side brick backup gates (manual Backups redeploy, job
   creation, first snapshot, rehearsal, alerting) are separate and recorded
   in Backups/PROVISIONING.md — untouched by this PR (they live in PR #21's
   files).

## Query-variant handling

A bare `path` token (no wildcard) matches exactly `/api/v1/backup/snapshot`;
Caddy path matchers ignore query strings, so the `?x=1` variant is blocked
by the same rule. No other API path is matched (`/api/v1/backup`,
`/api/v1/backup/snapshotX` still proxy — reproduced in the validation
below and asserted statically by `tests/brick-hook-block-assert.sh`).

## Relationship to PR #21

PR #21 (brick backup desired state) recorded "no public 404 block is needed"
under the internal-only contract and flagged the catch-all exposure instead
of changing Caddy. This follow-up supersedes that stance once merged and
live (the owner decided to prepare the santa-style block first). PR #21 is
untouched and its files are not modified here; this doc lives in
`ReverseProxy/` only to keep the two PRs conflict-free.

## Cloudflared drift (documented only — no change)

The checked-in `ReverseProxy/cloudflared/config.yml` routes
`brique.patates.club` → `caddy:8088`, a port with **no Caddyfile site**.
The tunnel runs `--token` (dashboard-managed ingress — the config file's
ingress is not what the live tunnel serves), and the same file omits santa's
public hostname entirely while santa's public site is verified live — so the
file is stale relative to the real ingress, not evidence of a broken brick
route. Recorded here as drift for the ReverseProxy owner; this PR does not
touch `cloudflared/` or the tunnel.

## Validation

Reproduced with the pinned `ghcr.io/authcrunch/authcrunch:v1.8.1` image
(embeds Caddy v2.11.9) — results recorded in the PR body:

- `caddy validate` on the adapted config;
- `caddy fmt --diff` byte-identical to origin/main's pre-existing one (the
  file's 4-space indentation is non-canonical on main too; this PR
  intentionally does not reformat);
- the new static assertion `tests/brick-hook-block-assert.sh`
  (`caddy adapt` + jq — no server started, no traffic), negative-tested;
- isolated behavioral check (ephemeral throwaway-network containers, fake
  200-upstreams for both brick upstreams, no host ports, no real traffic,
  cleaned up afterwards) — table in the PR body.
