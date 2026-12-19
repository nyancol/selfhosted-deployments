# APP: tooling / bao-operator — OpenBao operations bot: inventories AppRoles,
# rotates their SecretIDs and restores credentials at their documented
# locations. Metadata-only on KV: this identity never reads secret VALUES.
#
# NOTE (OpenBao 2.7): SecretID accessor endpoints (auth/approle/secret-id/*)
# no longer exist. Rotation is VALUE-based: read the current secret_id from
# its credential file, generate a replacement, verify, then destroy the old
# value via auth/approle/role/<name>/secret-id/destroy.
#
# KNOWN BOUNDARY (accept by design): OpenBao ACL globs are trailing-only, so
# role config reads and SecretID generation cannot be separated — read+update
# on auth/approle/role/* also allows EDITING roles (e.g. their policies).
# A compromised bao-operator can therefore mint credentials for any AppRole:
# treat its compromise as full compromise. Mitigations: short token TTLs,
# metadata-only KV access, credentials only on disk in 0600 bot homes.
path "auth/approle/role" {
  capabilities = ["list"]
}
path "auth/approle/role/*" {
  capabilities = ["read", "update", "list"]
}
path "secret/metadata" {
  capabilities = ["list"]
}
path "secret/metadata/*" {
  capabilities = ["list", "read"]
}
