#!/bin/sh
# Static assertion for the Brick Master Tracker backup-snapshot hook block.
#
# Verifies, against the ADAPTED config only (no Caddy server is started, no
# traffic is sent, nothing is reloaded):
#
#   1. exactly the two Brick site blocks proxy brick-tracker:5000 /
#      brick-tracker-preprod:5173;
#   2. each of them rejects the exact public path /api/v1/backup/snapshot with
#      a 404 (static_response status_code 404) whose matcher is exactly that
#      one path token — no wildcard, no other path (query strings are not part
#      of the path matcher, so the ?x=1 variant is blocked by the same rule);
#   3. that 404 route appears BEFORE the reverse_proxy route in the ordered
#      route list, so the hook path never reaches the app publicly;
#   4. the reverse_proxy route carries no matcher, so every other path still
#      proxies (the internal zerobyte -> brick-tracker:5000 container traffic
#      bypasses Caddy entirely and is unaffected either way);
#   5. no other site block matches the hook path.
#
# Usage: tests/brick-hook-block-assert.sh
# Requires: docker, jq. Image overridable via AUTHCRUNCH_IMAGE (default: the
# image pinned in ../docker-compose.yml, which embeds Caddy v2.11.9).
set -eu

IMAGE="${AUTHCRUNCH_IMAGE:-ghcr.io/authcrunch/authcrunch:v1.8.1}"
DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
WORK=$(mktemp -d "${TMPDIR:-/tmp}/brick-hook-assert.XXXXXX")
trap 'rm -rf "$WORK"' EXIT

fail() {
    echo "ASSERTION FAILED: $1" >&2
    exit 1
}

docker run --rm -v "$DIR/Caddyfile:/Caddyfile:ro" --entrypoint caddy \
    "$IMAGE" adapt --config /Caddyfile --adapter caddyfile \
    >"$WORK/adapted.json" 2>"$WORK/adapt.log" \
    || { cat "$WORK/adapt.log" >&2; fail "caddy adapt did not succeed"; }

HOOK_PATH='/api/v1/backup/snapshot'

for DIAL in 'brick-tracker:5000' 'brick-tracker-preprod:5173'; do
    SITE=$(jq -r --arg dial "$DIAL" '
        ."apps".http."servers" | to_entries[]
        | select([.value.routes[]?.handle[]?.upstreams[]?.dial // empty]
                 | index($dial))
        | .key' "$WORK/adapted.json" | paste -sd, -)
    [ -n "$SITE" ] || fail "no server proxies $DIAL"
    set -- $SITE
    [ $# -eq 1 ] || fail "more than one server proxies $DIAL: $SITE"

    LISTEN=$(jq -r --arg site "$SITE" \
        '."apps".http."servers"[$site].listen[0]' "$WORK/adapted.json")

    COUNT_404=$(jq -r --arg site "$SITE" --arg path "$HOOK_PATH" '
        ."apps".http."servers"[$site].routes
        | [to_entries[]
           | select(.value.match != null
                    and .value.match[0].path == [$path])
           | select(any(.value.handle[]?;
                        .handler == "static_response"
                        and ((.status_code | tostring) == "404")))]
        | length' "$WORK/adapted.json")
    [ "$COUNT_404" -eq 1 ] \
        || fail "$LISTEN ($DIAL): expected exactly one exact-path $HOOK_PATH -> 404 route, found $COUNT_404"

    IDX_404=$(jq -r --arg site "$SITE" --arg path "$HOOK_PATH" '
        ."apps".http."servers"[$site].routes
        | to_entries[]
        | select(.value.match[0].path == [$path])
        | .key' "$WORK/adapted.json")
    IDX_PROXY=$(jq -r --arg site "$SITE" --arg dial "$DIAL" '
        ."apps".http."servers"[$site].routes
        | to_entries[]
        | select([.value.handle[]?.upstreams[]?.dial // empty] | index($dial))
        | .key' "$WORK/adapted.json")
    [ "$IDX_404" -lt "$IDX_PROXY" ] \
        || fail "$LISTEN ($DIAL): 404 route (index $IDX_404) must precede the reverse_proxy route (index $IDX_PROXY)"

    NOMATCH_PROXY=$(jq -r --arg site "$SITE" --arg dial "$DIAL" --argjson idx "$IDX_PROXY" '
        ."apps".http."servers"[$site].routes[$idx]
        | select([.handle[]?.upstreams[]?.dial // empty] | index($dial))
        | .match == null' "$WORK/adapted.json")
    [ "$NOMATCH_PROXY" = "true" ] \
        || fail "$LISTEN ($DIAL): reverse_proxy route must have no matcher so all other paths still proxy"
done

# No other site may match the hook path.
EXTRA=$(jq -r --arg path "$HOOK_PATH" '
    ."apps".http."servers" | to_entries[]
    | select([.value.routes[]?.match[0].path // empty] | index($path))
    | select([.value.routes[]?.handle[]?.upstreams[]?.dial // empty]
             | any(. == "brick-tracker:5000" or . == "brick-tracker-preprod:5173") | not)
    | .key' "$WORK/adapted.json")
[ -z "$EXTRA" ] || fail "hook path also matched in non-brick server(s): $EXTRA"

echo "OK: both Brick sites (:8090 brick-tracker:5000, :8089 brick-tracker-preprod:5173) respond 404 for exactly $HOOK_PATH before reverse_proxy; all other paths still proxy."
