# Places hook path: public 404 block (proposed — not merged, not live)

Status: **PR only — nothing is merged, reloaded or live.** No Caddy
reload/restart, no Arcane sync/redeploy, no live service touched. The
running Caddy keeps passing every path until an owner-approved
forceRecreate redeploy happens after this merges.

Owner ruling (item 65): Places follows the santa/brick backup pattern —
this is the santa-PR-#12 / brick-PR-#22-style block, prepared before the
app endpoint exists so the Places endpoint (shipped by the app-side
worker in nyancol/1001-restaurants) activates into an already-blocked
public surface.

## What

Exact-path public 404 blocks for `/api/v1/backup/snapshot` on **both
public Places sites** in the `Caddyfile`, textually before the catch-all
`reverse_proxy` (santa PR #12 pattern, identical matcher + respond):

- `:8093` → `places:5173` — places **prod**. Public hostname
  `https://places.patates.club` (the app repo's `hermes.yaml`: prod url,
  `internal_target: places:5173`, `caddy: :8093`).
- `:8092` → `places-staging:5173` — places **staging/preprod**. Public
  hostname `https://places-staging.patates.club` (the app repo's
  `hermes.yaml`: preprod `caddy_target: places-staging:5173`,
  `caddy: :8092`; single preview slot).

Before this change both sites were **catch-alls** with no path filters.
After it, every other path still proxies (`reverse_proxy` stays
matcher-less); only the exact hook path is blocked.

## Why the block exists

Places is gaining the santa-proven pre-backup snapshot endpoint
(app-side PR, handled by the 1001-restaurants worker): zerobyte's
fail-closed pre-backup webhook triggers it before each restic run. The
endpoint is internal-only by contract — the approved caller is direct
zerobyte → `places:5173` container traffic on `caddy_public`, which
bypasses Caddy entirely. But the public sites proxy **every** path
through, so once the endpoint lands and activates, the hook path would be
publicly reachable through `:8092` and `:8093`, gated only by the app's
own bearer auth — exactly the santa exposure that ended in santa PR
#12's block (and the brick catch-all exposure pre-empted by brick PR
#22). The owner chose to block first this time too.

## Ordering requirement: the block must be live before the endpoint activates

1. This PR merges (files only — the Caddyfile is a bind mount; a merge
   changes nothing that runs).
2. **Owner-approved ReverseProxy redeploy.** Note the santa precedent
   (rollout evidence in Backups/PROVISIONING.md): a **default redeploy did
   NOT recreate Caddy** (bind-mounted config, compose config unchanged) —
   the santa block went live only through a **forceRecreate** redeploy. The
   same applies here; "merged" is not "live". Unlike the Backups project
   (whose `redeployPolicy=never` files-only behavior is verified), the
   places Arcane project's redeploy behavior is **not files-only-verified**
   — every merge that should stay files-only is owner-gated, and the
   Caddyfile merge specifically needs the standard forceRecreate step to
   take effect.
3. Only after the block is verified live (public 404 with zero bytes on both
   sites, other paths still 200/proxying) may the app-side endpoint PR
   activate the hook path (merge/deploy/enable).
4. The zerobyte-side places backup gates (Backups redeploy for the new
   webhook origin, schedule update via API or owner UI, first snapshot,
   rehearsal) are separate and recorded in Backups/PROVISIONING.md —
   decided there as unapplied desired state, untouched at runtime by this
   PR.

## Query-variant handling

A bare `path` token (no wildcard) matches exactly `/api/v1/backup/snapshot`;
Caddy path matchers ignore query strings, so the `?x=1` variant is blocked
by the same rule. No other API path is matched (`/api/v1/backup`,
`/api/v1/backup/snapshotX` still proxy — asserted statically by
`tests/places-hook-block-assert.sh`).

## Verified webhook origin (no change by this block)

The approved origin stays the app container itself:
`http://places:5173` — service/container name `places` and internal port
5173 verified 2026-12-20 from the app repo (nyancol/1001-restaurants
origin/main): the prod `compose.yaml` defines service `places` with
`PORT` defaulted to 3000, and the app's own port contract
(`openspec/specs/ops-lifecycle/spec.md` + `hermes.yaml`
`port_assertion: container_PORT_equals_caddy_target_no_host_publish`)
pins the prod container `PORT` to its Caddy target `places:5173` — the
same port this file has always proxied. Verified, not assumed; the
preprod twin is `places-staging:5173` (same contract, `internal_port:
5173`). Zerobyte and both places containers share `caddy_public` (the
santa precedent: required shared network), so no `extra_hosts` or new
network is needed. The public Caddy fallback is not approved.

## Validation

Reproduced with the pinned `ghcr.io/authcrunch/authcrunch:v1.8.1` image
(embeds Caddy v2.11.9) — results recorded in the PR body:

- `caddy validate` on the adapted config;
- `caddy fmt --diff` delta vs origin/main limited to the two new blocks
  (the file's 4-space indentation is non-canonical on main too; this PR
  intentionally does not reformat);
- the new static assertion `tests/places-hook-block-assert.sh`
  (`caddy adapt` + jq — no server started, no traffic), negative-tested;
- isolated behavioral check (ephemeral throwaway-network containers, fake
  200-upstreams for both places upstreams, no host ports, no real traffic,
  cleaned up afterwards) — table in the PR body.
