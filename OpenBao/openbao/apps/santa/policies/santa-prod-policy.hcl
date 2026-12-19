# APP: santa / env: prod
# Per-source sub-secrets: santa/prod/{app,pocketid,resend}
path "secret/data/santa/prod/*" {
  capabilities = ["read"]
}
path "secret/metadata/santa/prod" {
  capabilities = ["list", "read"]
}
path "secret/metadata/santa/prod/*" {
  capabilities = ["list", "read"]
}
