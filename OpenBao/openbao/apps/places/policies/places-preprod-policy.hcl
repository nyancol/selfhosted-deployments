# APP: places / env: preprod (GitHub Actions JWT federation)
path "secret/data/places/preprod/*" {
  capabilities = ["read"]
}
path "secret/metadata/places/preprod" {
  capabilities = ["list", "read"]
}
path "secret/metadata/places/preprod/*" {
  capabilities = ["list", "read"]
}
