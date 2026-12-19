# Pocket ID operator — rotates OIDC client secrets issued by Pocket ID and
# syncs them into each app's KV sub-secret (<app>/<env>/pocketid).
#
# The powerful Pocket ID admin API key itself lives at
# secret/tooling/pocketid-admin and is readable ONLY by this identity.
path "secret/data/tooling/pocketid-admin" {
  capabilities = ["read"]
}
path "secret/metadata/tooling/pocketid-admin" {
  capabilities = ["list", "read"]
}

# Convention grant: every OIDC client of every app, by folder structure
# secret/<app>/<env>/pocketid/<client-name> (e.g. santa/dev/pocketid/client_u2m).
# New apps and new clients are covered the moment they follow the layout.
# No delete: rotation mistakes are recovered via KV version history.
path "secret/data/+/+/pocketid/*" {
  capabilities = ["create", "read", "update", "patch"]
}
path "secret/metadata/+/+/pocketid" {
  capabilities = ["list", "read"]
}
path "secret/metadata/+/+/pocketid/*" {
  capabilities = ["list", "read"]
}

# OpenBao's own OIDC login client (the "openbao-login" client in Pocket ID).
# Updating this rotates the secret humans use to log into OpenBao — handle
# with care, an invalid value here locks out interactive admin login.
path "auth/oidc/config" {
  capabilities = ["read", "update"]
}
