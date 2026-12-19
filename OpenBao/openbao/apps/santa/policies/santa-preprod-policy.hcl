# APP: santa / env: preprod (GitHub Actions JWT federation)
# Per-source sub-secrets: santa/preprod/{app,pocketid,resend}
path "secret/data/santa/preprod/*" {
  capabilities = ["read"]
}
path "secret/metadata/santa/preprod" {
  capabilities = ["list", "read"]
}
path "secret/metadata/santa/preprod/*" {
  capabilities = ["list", "read"]
}
