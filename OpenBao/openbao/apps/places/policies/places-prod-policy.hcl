# APP: places / env: prod
path "secret/data/places/prod/*" {
  capabilities = ["read"]
}
path "secret/metadata/places/prod" {
  capabilities = ["list", "read"]
}
path "secret/metadata/places/prod/*" {
  capabilities = ["list", "read"]
}
