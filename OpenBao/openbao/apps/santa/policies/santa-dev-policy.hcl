# APP: santa / env: dev (+ shared tooling/stitch)
# Per-source sub-secrets: santa/dev/{app,pocketid,resend}
path "secret/data/santa/dev/*" {
  capabilities = ["read"]
}
path "secret/metadata/santa/dev" {
  capabilities = ["list", "read"]
}
path "secret/metadata/santa/dev/*" {
  capabilities = ["list", "read"]
}
path "secret/data/tooling/stitch" {
  capabilities = ["read"]
}
path "secret/metadata/tooling/stitch" {
  capabilities = ["list", "read"]
}
