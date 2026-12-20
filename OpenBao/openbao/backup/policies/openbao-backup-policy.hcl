# OpenBao platform backup — snapshot runner AppRole (BACKUP-DESIGN.md §3.4).
#
# Scope of this identity, exactly as owner-approved:
# - `read` on sys/storage/raft/snapshot: the official raft snapshot endpoint
#   only. `sudo` is NOT granted by default — add it ONLY if a future
#   owner-approved rollout capability test proves the save fails without it
#   (the Vault lineage commonly requires sudo on this path; OpenBao's upstream
#   snapshot-agent doc grants only "read"). Record the verified minimum then.
# - Metadata-NAMES-ONLY inventory grant (owner-approved for the manifest,
#   §3.3a): KV metadata list/read and the AppRole role-name list. KV metadata
#   carries no secret values and the AppRole list is names only — this policy
#   grants NO access to secret/data/* ever.
# - NO restore capability of any kind: restores are owner-run with root
#   (RESTORE-RUNBOOK.md); automation never restores.
path "sys/storage/raft/snapshot" {
  capabilities = ["read"]
}

# Metadata names only — never values (no secret/data/* path is granted).
path "secret/metadata" {
  capabilities = ["list"]
}
path "secret/metadata/*" {
  capabilities = ["list", "read"]
}
path "auth/approle/role" {
  capabilities = ["list"]
}
